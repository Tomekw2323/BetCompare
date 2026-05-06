/**
 * Flask backend origin without trailing slash.
 * Set `NEXT_PUBLIC_BACKEND_URL` if the API is not on localhost:5000.
 */
export function getPublicBackendOrigin(): string {
  const raw = typeof process !== 'undefined' ? process.env.NEXT_PUBLIC_BACKEND_URL : undefined;
  if (raw && raw.length > 0) return raw.replace(/\/+$/, '');
  return 'http://localhost:5000';
}
