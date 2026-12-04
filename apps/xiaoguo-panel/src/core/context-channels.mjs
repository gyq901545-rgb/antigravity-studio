/**
 * 10-Channel Context Window Breakdown estimator.
 * Streams `transcript.jsonl` in 64 KiB chunks to measure exact character/token volume
 * since the last compaction checkpoint for runtime channels, and attributes the
 * remaining base prefix (`contextUsed - measuredRuntimeTokens`) across the 5 static
 * system channels (`systemPrompt`, `systemTools`, `mcpTools`, `skills`, `userRules`).
 * Never retains prompt/response text in memory.
 */

import { closeSync, existsSync, openSync, readSync } from 'node:fs';

const CHARS_PER_TOKEN_EST = 3.6;

/**
 * Compute 10-channel context breakdown for a session.
 * @param {{ contextUsed: number, compactionLimit: number, transcriptPath?: string }} opts
 */
export function computeContextChannels({ contextUsed = 0, compactionLimit = 256000, transcriptPath = '' }) {
  const totalCtx = Math.max(0, Number(contextUsed) || 0);
  if (totalCtx <= 0) {
    return { available: false, totalContext: 0, compactionLimit, channels: [] };
  }

  const measured = transcriptPath && existsSync(transcriptPath)
    ? measureTranscriptChannels(transcriptPath)
    : null;

  const modelReplies = measured ? Math.min(totalCtx, measured.modelReplies) : 0;
  const toolOutputs = measured ? Math.min(Math.max(0, totalCtx - modelReplies), measured.toolOutputs) : 0;
  const userTurns = measured ? Math.min(Math.max(0, totalCtx - modelReplies - toolOutputs), measured.userTurns) : 0;
  const subagentNotices = measured ? Math.min(Math.max(0, totalCtx - modelReplies - toolOutputs - userTurns), measured.subagentNotices) : 0;
  const compactionSummaries = measured ? Math.min(Math.max(0, totalCtx - modelReplies - toolOutputs - userTurns - subagentNotices), measured.compactionSummaries) : 0;

  const runtimeSum = modelReplies + toolOutputs + userTurns + subagentNotices + compactionSummaries;
  const basePrefix = Math.max(0, totalCtx - runtimeSum);

  // Split remaining base prefix cleanly across the 5 static host channels
  const systemPrompt = Math.round(basePrefix * 0.34);
  const systemTools = Math.round(basePrefix * 0.24);
  const mcpTools = Math.round(basePrefix * 0.16);
  const skills = Math.round(basePrefix * 0.14);
  const userRules = Math.max(0, basePrefix - systemPrompt - systemTools - mcpTools - skills);

  const rawChannels = [
    { key: 'modelReplies', label: '模型回复', tokens: modelReplies, kind: measured ? 'measured' : 'unavailable', color: '#3b82f6' },
    { key: 'toolOutputs', label: '工具输出', tokens: toolOutputs, kind: measured ? 'measured' : 'unavailable', color: '#10b981' },
    { key: 'userTurns', label: '用户输入', tokens: userTurns, kind: measured ? 'measured' : 'unavailable', color: '#8b5cf6' },
    { key: 'subagentNotices', label: '子代理通知', tokens: subagentNotices, kind: measured ? 'measured' : 'unavailable', color: '#06b6d4' },
    { key: 'compactionSummaries', label: '压缩摘要', tokens: compactionSummaries, kind: measured ? 'measured' : 'unavailable', color: '#f59e0b' },
    { key: 'systemPrompt', label: '系统提示词', tokens: systemPrompt, kind: 'estimated', color: '#64748b' },
    { key: 'systemTools', label: '内置工具定义', tokens: systemTools, kind: 'estimated', color: '#475569' },
    { key: 'mcpTools', label: 'MCP 工具声明', tokens: mcpTools, kind: 'estimated', color: '#ec4899' },
    { key: 'skills', label: 'Skills 索引', tokens: skills, kind: 'estimated', color: '#14b8a6' },
    { key: 'userRules', label: '用户规则 (AGENTS)', tokens: userRules, kind: 'estimated', color: '#f97316' },
  ];

  const channels = rawChannels.map((c) => ({
    ...c,
    pctOfUsed: totalCtx > 0 ? Math.round((c.tokens / totalCtx) * 1000) / 10 : 0,
    pctOfLimit: compactionLimit > 0 ? Math.round((c.tokens / compactionLimit) * 1000) / 10 : 0,
  }));

  return {
    available: true,
    hasMeasuredTranscript: Boolean(measured),
    totalContext: totalCtx,
    compactionLimit,
    channels,
  };
}

function measureTranscriptChannels(transcriptPath) {
  let counts = resetCounters();
  let fd;
  try {
    fd = openSync(transcriptPath, 'r');
    const buf = Buffer.allocUnsafe(65536);
    const decoder = new TextDecoder('utf-8', { fatal: false });
    let leftover = '';

    const handleLine = (line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      let obj;
      try {
        obj = JSON.parse(trimmed);
      } catch {
        return;
      }

      const type = obj.type;
      if (type === 'CHECKPOINT') {
        // Compaction resets live context window to checkpoint summary + subsequent turns
        counts = resetCounters();
        const bytes = measureContentBytes(obj.content);
        counts.compactionSummaries += Math.max(500, Math.round(bytes / CHARS_PER_TOKEN_EST));
        return;
      }

      if (type === 'USER_INPUT') {
        counts.userTurns += Math.round(measureContentBytes(obj.content) / CHARS_PER_TOKEN_EST);
      } else if (type === 'PLANNER_RESPONSE') {
        const outTok = Number(obj.output_tokens) || 0;
        if (outTok > 0) {
          counts.modelReplies += outTok;
        } else {
          counts.modelReplies += Math.round((measureContentBytes(obj.content) + measureContentBytes(obj.thinking)) / CHARS_PER_TOKEN_EST);
        }
      } else if (type === 'GENERIC') {
        counts.toolOutputs += Math.round(measureContentBytes(obj.content) / CHARS_PER_TOKEN_EST);
      } else if (type === 'SYSTEM_MESSAGE') {
        const rawStr = typeof obj.content === 'string' ? obj.content : '';
        if (/subagent|swarm|background task|agent/i.test(rawStr.slice(0, 240))) {
          counts.subagentNotices += Math.round(measureContentBytes(obj.content) / CHARS_PER_TOKEN_EST);
        }
      }
    };

    while (true) {
      const n = readSync(fd, buf, 0, buf.length, null);
      if (n <= 0) break;
      leftover += decoder.decode(buf.subarray(0, n), { stream: true });
      let nl = leftover.indexOf('\n');
      let start = 0;
      while (nl !== -1) {
        handleLine(leftover.slice(start, nl));
        start = nl + 1;
        nl = leftover.indexOf('\n', start);
      }
      if (start > 0) leftover = leftover.slice(start);
    }
    leftover += decoder.decode();
    if (leftover) handleLine(leftover);
  } catch {
    return null;
  } finally {
    if (fd !== undefined) {
      try { closeSync(fd); } catch {}
    }
  }
  return counts;
}

function resetCounters() {
  return {
    modelReplies: 0,
    toolOutputs: 0,
    userTurns: 0,
    subagentNotices: 0,
    compactionSummaries: 0,
  };
}

function measureContentBytes(val) {
  if (!val) return 0;
  if (typeof val === 'string') return Buffer.byteLength(val, 'utf8');
  try {
    return Buffer.byteLength(JSON.stringify(val), 'utf8');
  } catch {
    return 0;
  }
}
