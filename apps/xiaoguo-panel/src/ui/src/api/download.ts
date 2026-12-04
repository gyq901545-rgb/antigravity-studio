import type { ApiClient } from './client';
import { ApiError } from './client';

/**
 * Authenticated export download via fetch + Blob so custom headers from `getHeaders()` work in embed mode.
 */
export async function downloadAuthenticatedExport(
  client: ApiClient,
  params: Record<string, string | number | undefined>,
  fallbackName: string,
): Promise<string> {
  const url = client.url('api/export', params);
  const res = await fetch(url, {
    method: 'GET',
    headers: client.buildHeaders({ Accept: '*/*' }),
    credentials: 'same-origin',
  });
  if (!res.ok) {
    throw new ApiError(`导出失败 (HTTP ${res.status})`, res.status);
  }
  const cd = res.headers.get('content-disposition') || '';
  const nameMatch = /filename="?([^";\n]+)"?/i.exec(cd);
  const filename = nameMatch ? nameMatch[1] : fallbackName;
  const blob = await res.blob();
  const objUrl = URL.createObjectURL(blob);
  try {
    const a = document.createElement('a');
    a.href = objUrl;
    a.download = filename;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(objUrl), 2000);
  }
  return filename;
}
