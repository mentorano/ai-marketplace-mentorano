// HTTP calls to serve.py. Every failure throws an Error with the server's {"error": ...} text.

async function call(method, path, body, contentType) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers["Content-Type"] = contentType || "application/json";
    init.body = contentType ? body : JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    throw new Error(`cannot reach the review server (${err.message}); is serve.py still running?`);
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!res.ok) {
    const msg = (data && data.error) || text || res.statusText;
    const err = new Error(`${method} ${path}: ${res.status} ${msg}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const getSession = () => call("GET", "/api/session");
export const getManifest = (n) => call("GET", `/api/manifest?version=${encodeURIComponent(n)}`);
export const createComment = (body) => call("POST", "/api/comments", body);
export const updateComment = (id, body) => call("PATCH", `/api/comments/${encodeURIComponent(id)}`, body);
export const deleteComment = (id) => call("DELETE", `/api/comments/${encodeURIComponent(id)}`);
export const uploadFrame = (id, blob) => call("POST", `/api/frames/${encodeURIComponent(id)}`, blob, "image/png");
// segment mode (an `assemble` build): the pieces of version n, accept and undo
export const getSegments = (n) => call("GET", `/api/segments?version=${encodeURIComponent(n)}`);
export const acceptSegment = (id, body) => call("POST", `/api/segments/${encodeURIComponent(id)}/accept`, body);
export const unacceptSegment = (id) => call("DELETE", `/api/segments/${encodeURIComponent(id)}/accept`);
