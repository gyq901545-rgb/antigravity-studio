/**
 * Fail-closed zero-dependency Protobuf wire decoder for Antigravity SQLite blobs
 * (`steps.metadata`, `steps.step_payload`, `gen_metadata.data`).
 * Strict bounds, strict 10-byte / 64-bit varint overflow rejection, and safe-integer enforcement.
 */

export class ProtobufTruncatedError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ProtobufTruncatedError';
  }
}

const MAX_SAFE_BIGINT = BigInt(Number.MAX_SAFE_INTEGER);
const MAX_PROTO_FIELD_NUMBER = (2 ** 29) - 1;

/**
 * Decode a single Protobuf base-128 varint as unsigned BigInt within `limit`.
 * Fails closed (`ProtobufTruncatedError`) on EOF, >10 bytes, or >64-bit unsigned overflow.
 * Allows valid 64-bit signed negative (`-1` = 10-byte two's-complement) and 64-bit ID fields.
 * @param {Uint8Array} buf
 * @param {number} offset
 * @param {number} [limit=buf.length]
 * @returns {{ value: bigint, nextOffset: number }}
 */
export function decodeVarintBigInt(buf, offset, limit = buf?.length) {
  if (!(buf instanceof Uint8Array)
    || !Number.isInteger(offset)
    || !Number.isInteger(limit)
    || offset < 0
    || limit < 0
    || limit > buf.length
    || offset >= limit) {
    throw new ProtobufTruncatedError('Invalid varint buffer bounds or unexpected EOF');
  }

  let result = 0n;
  let shift = 0n;
  let pos = offset;

  for (let count = 0; count < 10; count++) {
    if (pos >= limit) {
      throw new ProtobufTruncatedError('Unterminated varint at EOF');
    }
    const b = buf[pos++];
    // 10th byte of an unsigned 64-bit varint cannot continue (bit 7) and can only hold bit 0 (0x00 or 0x01)
    if (count === 9 && (b & 0xfe) !== 0) {
      throw new ProtobufTruncatedError('Varint overflow (>64 bits)');
    }
    result |= BigInt(b & 0x7f) << shift;
    if ((b & 0x80) === 0) {
      return { value: result, nextOffset: pos };
    }
    shift += 7n;
  }

  throw new ProtobufTruncatedError('Varint exceeded 10-byte limit');
}

/**
 * Decode a single Protobuf base-128 varint starting at `offset` within `limit`.
 * Fails closed (`ProtobufTruncatedError`) on EOF, >10 bytes, 64-bit overflow, or >MAX_SAFE_INTEGER.
 * @param {Uint8Array} buf
 * @param {number} offset
 * @param {number} [limit=buf.length]
 * @returns {{ value: number, nextOffset: number }}
 */
export function decodeVarint(buf, offset, limit = buf?.length) {
  const { value, nextOffset } = decodeVarintBigInt(buf, offset, limit);
  if (value > MAX_SAFE_BIGINT) {
    throw new ProtobufTruncatedError('Varint exceeds Number.MAX_SAFE_INTEGER');
  }
  return { value: Number(value), nextOffset };
}

/**
 * Decode packed varints from a length-delimited field buffer (fail-closed).
 * @param {Uint8Array} buf
 * @returns {number[]}
 */
export function decodePackedVarints(buf) {
  if (!(buf instanceof Uint8Array)) {
    throw new ProtobufTruncatedError('Invalid buffer for packed varints');
  }
  const out = [];
  let offset = 0;
  while (offset < buf.length) {
    const { value, nextOffset } = decodeVarint(buf, offset, buf.length);
    out.push(value);
    offset = nextOffset;
  }
  return out;
}

/**
 * Parse top-level wire fields from a Protobuf buffer.
 * Throws `ProtobufTruncatedError` on invalid bounds, truncated fields, overflow, or invalid wire types.
 * @param {Uint8Array} buf
 * @param {number} [start=0]
 * @param {number} [end=buf.length]
 * @returns {Array<{ fn: number, wt: number, val: number | Uint8Array }>}
 */
export function parseProto(buf, start = 0, end = buf?.length ?? 0) {
  if (!(buf instanceof Uint8Array)) {
    throw new ProtobufTruncatedError('Expected Uint8Array buffer');
  }
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start || end > buf.length) {
    throw new ProtobufTruncatedError(`Invalid parseProto slice range [${start}, ${end}) for buffer length ${buf.length}`);
  }

  const fields = [];
  let offset = start;
  const limit = end;

  while (offset < limit) {
    const tagRes = decodeVarint(buf, offset, limit);
    offset = tagRes.nextOffset;
    const tag = tagRes.value;
    const fn = Math.floor(tag / 8);
    const wt = tag % 8;
    if (!Number.isSafeInteger(tag) || fn < 1 || fn > MAX_PROTO_FIELD_NUMBER) {
      throw new ProtobufTruncatedError(`Invalid Protobuf field tag ${tag}`);
    }

    if (wt === 0) {
      const valRes = decodeVarintBigInt(buf, offset, limit);
      offset = valRes.nextOffset;
      const val = valRes.value <= MAX_SAFE_BIGINT
        ? Number(valRes.value)
        : BigInt.asIntN(64, valRes.value);
      fields.push({ fn, wt, val });
    } else if (wt === 2) {
      const lenRes = decodeVarint(buf, offset, limit);
      offset = lenRes.nextOffset;
      const len = lenRes.value;
      if (len < 0 || offset + len > limit) {
        throw new ProtobufTruncatedError(`Length-delimited field ${fn} exceeds buffer bounds (need ${len}, have ${limit - offset})`);
      }
      fields.push({ fn, wt, val: buf.subarray(offset, offset + len) });
      offset += len;
    } else if (wt === 1) {
      if (offset + 8 > limit) {
        throw new ProtobufTruncatedError(`Fixed64 field ${fn} truncated`);
      }
      fields.push({ fn, wt, val: buf.subarray(offset, offset + 8) });
      offset += 8;
    } else if (wt === 5) {
      if (offset + 4 > limit) {
        throw new ProtobufTruncatedError(`Fixed32 field ${fn} truncated`);
      }
      fields.push({ fn, wt, val: buf.subarray(offset, offset + 4) });
      offset += 4;
    } else {
      throw new ProtobufTruncatedError(`Unsupported wire type ${wt} on field ${fn}`);
    }
  }
  return fields;
}

export function parseProtoTimestamp(raw) {
  if (!(raw instanceof Uint8Array) || raw.length === 0) return 0;
  let seconds = 0;
  let nanos = 0;
  for (const f of parseProto(raw)) {
    if (f.wt !== 0) continue;
    if (f.fn === 1) seconds = Number(f.val);
    else if (f.fn === 2) nanos = Number(f.val);
  }
  if (!seconds && !nanos) return 0;
  return seconds + nanos / 1e9;
}

export function extractUsageDict(raw) {
  if (!(raw instanceof Uint8Array) || raw.length === 0) return null;
  let inputUncached = 0;
  let output = 0;
  let cacheRead = 0;
  let thinking = null;
  let text = null;
  for (const f of parseProto(raw)) {
    if (f.wt !== 0) continue;
    const rawNum = Number(f.val);
    const v = Number.isFinite(rawNum) && rawNum >= 0 ? rawNum : null;
    if (v === null) continue;
    if (f.fn === 2) inputUncached = v;
    else if (f.fn === 3) output = v;
    else if (f.fn === 4 || f.fn === 5) cacheRead += v;
    else if (f.fn === 9) thinking = v;
    else if (f.fn === 10) text = v;
  }
  if (inputUncached > 0 || cacheRead > 0 || output > 0) {
    let hasThinkingSplit = thinking !== null || text !== null;
    let splitInconsistent = false;
    let resolvedThinking = thinking;
    let resolvedText = text;

    if (hasThinkingSplit) {
      if (resolvedThinking !== null && resolvedThinking > output) {
        splitInconsistent = true;
      } else if (resolvedText !== null && resolvedText > output) {
        splitInconsistent = true;
      } else if (resolvedThinking !== null && resolvedText !== null && resolvedThinking + resolvedText > output) {
        splitInconsistent = true;
      } else if (resolvedThinking !== null && resolvedText === null) {
        resolvedText = Math.max(0, output - resolvedThinking);
      } else if (resolvedText !== null && resolvedThinking === null) {
        resolvedThinking = Math.max(0, output - resolvedText);
      }

      if (splitInconsistent) {
        hasThinkingSplit = false;
        resolvedThinking = null;
        resolvedText = null;
      }
    }

    return {
      inputUncached,
      output,
      cacheRead,
      thinking: resolvedThinking,
      text: resolvedText,
      hasThinkingSplit,
      splitInconsistent,
    };
  }
  return null;
}

const utf8Decoder = new TextDecoder('utf-8', { fatal: false });

export function parseStepMetadata(raw) {
  let tStart = 0;
  let tFirstToken = 0;
  let tEnd = 0;
  let usage = null;
  if (!(raw instanceof Uint8Array) || raw.length === 0) {
    return { ok: true, truncated: false, tStart, tFirstToken, tEnd, usage };
  }
  try {
    for (const f of parseProto(raw)) {
      if (f.wt !== 2 || !(f.val instanceof Uint8Array)) continue;
      if (f.fn === 1) tStart = parseProtoTimestamp(f.val);
      else if (f.fn === 6) tFirstToken = parseProtoTimestamp(f.val);
      else if (f.fn === 7) tEnd = parseProtoTimestamp(f.val);
      else if (f.fn === 9) usage = extractUsageDict(f.val);
    }
    return { ok: true, truncated: false, tStart, tFirstToken, tEnd, usage };
  } catch (err) {
    if (err instanceof ProtobufTruncatedError) {
      return { ok: false, truncated: true, tStart: 0, tFirstToken: 0, tEnd: 0, usage: null, error: err.message };
    }
    throw err;
  }
}

export function parseCompactStepPayload(raw) {
  let isCollapse = false;
  let summaryBytes = 0;
  if (!(raw instanceof Uint8Array) || raw.length === 0) {
    return { ok: true, truncated: false, isCollapse, summaryBytes };
  }
  try {
    for (const f of parseProto(raw)) {
      if (f.fn === 30 && f.wt === 2 && f.val instanceof Uint8Array) {
        for (const sf of parseProto(f.val)) {
          if (sf.fn === 24 && sf.wt === 0 && sf.val === 1) isCollapse = true;
          else if (sf.fn === 5 && sf.wt === 2 && sf.val instanceof Uint8Array) summaryBytes = sf.val.length;
        }
      }
    }
    return { ok: true, truncated: false, isCollapse, summaryBytes };
  } catch (err) {
    if (err instanceof ProtobufTruncatedError) {
      return { ok: false, truncated: true, isCollapse: false, summaryBytes: 0, error: err.message };
    }
    throw err;
  }
}

export function parseGenMetadataBlob(raw) {
  const stepIndices = [];
  const entries = [];
  if (!(raw instanceof Uint8Array) || raw.length === 0) {
    return { ok: true, truncated: false, stepIndices, entries };
  }

  try {
    for (const f of parseProto(raw)) {
      if (f.fn === 2) {
        if (f.wt === 2 && f.val instanceof Uint8Array) {
          stepIndices.push(...decodePackedVarints(f.val));
        } else if (f.wt === 0) {
          stepIndices.push(Number(f.val));
        }
      } else if (f.fn === 1 && f.wt === 2 && f.val instanceof Uint8Array) {
        let modelName = '';
        let modelDisplay = '';
        let retryCount = 0;
        let ttftSec = 0;
        let streamSec = 0;
        let estCtx = 0;
        let compactedFlag = 0;
        let compactLimit = 0;
        let cumulativeUsage = null;
        const attemptUsages = [];

        for (const sf of parseProto(f.val)) {
          if (sf.fn === 19 && sf.wt === 2 && sf.val instanceof Uint8Array) {
            modelName = utf8Decoder.decode(sf.val).trim().toLowerCase();
          } else if (sf.fn === 21 && sf.wt === 2 && sf.val instanceof Uint8Array) {
            modelDisplay = utf8Decoder.decode(sf.val).trim();
          } else if (sf.fn === 14 && sf.wt === 0) {
            retryCount = Number(sf.val) || 0;
          } else if (sf.fn === 11 && sf.wt === 2 && sf.val instanceof Uint8Array) {
            ttftSec = parseProtoTimestamp(sf.val);
          } else if (sf.fn === 12 && sf.wt === 2 && sf.val instanceof Uint8Array) {
            streamSec = parseProtoTimestamp(sf.val);
          } else if (sf.fn === 9 && sf.wt === 2 && sf.val instanceof Uint8Array) {
            for (const cf of parseProto(sf.val)) {
              if (cf.fn === 10 && cf.wt === 2 && cf.val instanceof Uint8Array) {
                for (const kf of parseProto(cf.val)) {
                  if (kf.wt !== 0) continue;
                  if (kf.fn === 1) estCtx = Number(kf.val) || 0;
                  else if (kf.fn === 2) compactedFlag = Number(kf.val) || 0;
                  else if (kf.fn === 4) compactLimit = Number(kf.val) || 0;
                }
              }
            }
          } else if (sf.fn === 4 && sf.wt === 2 && sf.val instanceof Uint8Array && !cumulativeUsage) {
            cumulativeUsage = extractUsageDict(sf.val);
          } else if (sf.fn === 17 && sf.wt === 2 && sf.val instanceof Uint8Array) {
            for (const tf of parseProto(sf.val)) {
              if (tf.fn === 2 && tf.wt === 2 && tf.val instanceof Uint8Array) {
                const u = extractUsageDict(tf.val);
                if (u) {
                  attemptUsages.push(u);
                  break;
                }
              }
            }
          }
        }

        entries.push({
          modelName,
          modelDisplay,
          retryCount,
          ttftSec,
          streamSec,
          estCtx,
          compactedFlag,
          compactLimit,
          cumulativeUsage,
          attemptUsages,
        });
      }
    }
    return { ok: true, truncated: false, stepIndices, entries };
  } catch (err) {
    if (err instanceof ProtobufTruncatedError) {
      return { ok: false, truncated: true, stepIndices: [], entries: [], error: err.message };
    }
    throw err;
  }
}
