/* Shared frontend helpers: API client, auth/session, polling, rendering. */
(function () {
  const state = {
    token: localStorage.getItem("lp_token"),
    user: null,
  };
  try {
    state.user = JSON.parse(localStorage.getItem("lp_user") || "null");
  } catch (e) {
    state.user = null;
  }

  function setSession(token, user) {
    state.token = token;
    state.user = user;
    localStorage.setItem("lp_token", token);
    localStorage.setItem("lp_user", JSON.stringify(user));
  }

  function logout(redirect) {
    state.token = null;
    state.user = null;
    localStorage.removeItem("lp_token");
    localStorage.removeItem("lp_user");
    if (redirect !== false) {
      window.location.href = "/login";
    }
  }

  async function api(path, options) {
    options = options || {};
    const headers = Object.assign({}, options.headers || {});
    if (state.token) {
      headers["Authorization"] = "Bearer " + state.token;
    }
    let body = options.body;
    if (
      body !== undefined &&
      body !== null &&
      typeof body !== "string" &&
      !(body instanceof FormData) &&
      !(body instanceof Blob)
    ) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, Object.assign({}, options, { headers, body }));
    } catch (err) {
      throw new Error("Server unreachable: " + err.message);
    }
    const text = await response.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (e) {
        data = text;
      }
    }
    if (response.status === 401 && path !== "/api/auth/login") {
      logout();
      throw new Error((data && data.detail) || "Login required");
    }
    if (!response.ok) {
      let detail = response.statusText;
      if (data && data.detail !== undefined) {
        detail =
          typeof data.detail === "string"
            ? data.detail
            : JSON.stringify(data.detail);
      }
      const error = new Error(detail || "Request failed");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function badge(status) {
    const text = String(status || "");
    return '<span class="badge st-' + esc(text) + '">' + esc(text) + "</span>";
  }

  function fmtDate(value) {
    if (!value) return "";
    return String(value).replace("T", " ").slice(0, 19);
  }

  let toastTimer = null;
  function toast(message, isError) {
    let el = document.getElementById("toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "toast";
      document.body.appendChild(el);
    }
    el.textContent = message;
    el.className = "show" + (isError ? " error" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.className = "";
    }, isError ? 6000 : 3200);
  }

  function renderNav() {
    const user = state.user;
    if (!user) return;
    const who = document.getElementById("nav-user");
    if (who) {
      who.textContent = user.email + " (" + user.role + ")";
    }
    const links = document.querySelectorAll("header.nav a[data-role]");
    links.forEach(function (link) {
      if (link.getAttribute("data-role") !== user.role) {
        link.style.display = "none";
      }
    });
    const logoutBtn = document.getElementById("logout-btn");
    if (logoutBtn) {
      logoutBtn.onclick = function () {
        logout();
      };
    }
  }

  async function requireAnyRole(roles) {
    if (!state.token) {
      window.location.href = "/login";
      return null;
    }
    try {
      const user = await api("/api/auth/me");
      state.user = user;
      localStorage.setItem("lp_user", JSON.stringify(user));
      if (roles.indexOf(user.role) < 0) {
        window.location.href =
          user.role === "admin"
            ? "/admin"
            : user.role === "lead"
            ? "/lead"
            : "/annotator";
        return null;
      }
      renderNav();
      return user;
    } catch (e) {
      logout();
      return null;
    }
  }

  async function requireRole(role) {
    return requireAnyRole([role]);
  }

  function startPolling(fn, ms) {
    let busy = false;
    async function tick() {
      if (document.hidden || busy) return;
      busy = true;
      try {
        await fn();
      } catch (e) {
        console.warn("poll failed:", e.message);
      } finally {
        busy = false;
      }
    }
    tick();
    const id = setInterval(tick, ms || 3000);
    return id;
  }

  async function downloadBlob(path, filename, options) {
    options = options || {};
    const headers = Object.assign(
      { Authorization: "Bearer " + state.token },
      options.headers || {}
    );
    let body = options.body;
    if (
      body !== undefined &&
      body !== null &&
      typeof body !== "string" &&
      !(body instanceof FormData) &&
      !(body instanceof Blob)
    ) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    const response = await fetch(
      path,
      Object.assign({ method: options.method || "GET" }, options, {
        headers,
        body,
      })
    );
    if (!response.ok) {
      let msg = response.statusText;
      try {
        const data = await response.json();
        if (data && data.detail) msg = data.detail;
      } catch (e) {}
      throw new Error(msg);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "download.zip";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 2000);
  }

  async function launchLabelme(action) {
    try {
      const data = await api("/api/launch/tokens", {
        method: "POST",
        body: { action: action || "dashboard" },
      });
      toast("Opening labelme (one-time launch token, expires in " + data.expires_in + "s)");
      window.location.href = data.protocol_url;
      return data;
    } catch (err) {
      toast(err.message || "Could not launch labelme", true);
      return null;
    }
  }

  // ---- canonical dataset packaging (browser, no external libs) ---------
  const IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"];
  const IGNORED_DIRS = [".git", "__pycache__", ".labelme_batch_backup", ".pytest_cache"];
  const textEncoder = new TextEncoder();
  const textDecoder = new TextDecoder();

  function utf8Compare(a, b) {
    const aa = textEncoder.encode(a);
    const bb = textEncoder.encode(b);
    const len = Math.min(aa.length, bb.length);
    for (let i = 0; i < len; i++) {
      if (aa[i] !== bb[i]) return aa[i] - bb[i];
    }
    return aa.length - bb.length;
  }

  async function sha256Hex(bytes) {
    if (!window.crypto || !window.crypto.subtle) {
      throw new Error("SHA-256 is unavailable in this browser context (use 127.0.0.1 or localhost).");
    }
    const digest = await window.crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest))
      .map(function (b) { return b.toString(16).padStart(2, "0"); })
      .join("");
  }

  let crcTable = null;
  function getCrcTable() {
    if (crcTable) return crcTable;
    crcTable = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) {
        c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
      }
      crcTable[n] = c >>> 0;
    }
    return crcTable;
  }

  function crc32(bytes) {
    const table = getCrcTable();
    let crc = 0xffffffff;
    for (let i = 0; i < bytes.length; i++) {
      crc = table[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
    }
    return (crc ^ 0xffffffff) >>> 0;
  }

  function normalizeRelPath(raw) {
    const value = String(raw || "").trim();
    if (!value) throw new Error("Path is empty");
    if (value.length > 320) throw new Error("Path is too long: " + value.slice(0, 80));
    if (value.includes("\\")) throw new Error("Backslashes are not allowed: " + value);
    if (value.startsWith("/")) throw new Error("Absolute paths are not allowed: " + value);
    if (/^[A-Za-z]:/.test(value)) throw new Error("Drive-letter paths are not allowed: " + value);
    for (let i = 0; i < value.length; i++) {
      const code = value.charCodeAt(i);
      if (code < 32 || code === 127) throw new Error("Path contains control characters");
    }
    if (value.includes(":")) throw new Error("Colons are not allowed: " + value);
    const parts = value.split("/");
    parts.forEach(function (part) {
      if (!part || part === "." || part === "..") {
        throw new Error("Path contains an unsafe segment: " + value);
      }
      if (part !== part.replace(/[ .]+$/, "")) {
        throw new Error("Path segments must not end with spaces or dots: " + value);
      }
    });
    return parts.join("/");
  }

  function safeSlug(name, maxLength) {
    let slug = String(name || "").trim().replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._-]+|[._-]+$/g, "");
    if (!slug) slug = "dataset";
    slug = slug.slice(0, maxLength || 80).replace(/[._-]+$/g, "") || "dataset";
    return slug;
  }

  function stableValue(value) {
    if (Array.isArray(value)) return value.map(stableValue);
    if (value && typeof value === "object") {
      const out = {};
      Object.keys(value).sort().forEach(function (key) {
        out[key] = stableValue(value[key]);
      });
      return out;
    }
    return value;
  }

  function stableJson(value, pretty) {
    return JSON.stringify(stableValue(value), null, pretty ? 2 : 0) + (pretty ? "\n" : "");
  }

  function dirnamePosix(path) {
    const idx = path.lastIndexOf("/");
    return idx < 0 ? "" : path.slice(0, idx);
  }

  function relativePosix(fromDir, toPath) {
    const from = fromDir ? fromDir.split("/") : [];
    const to = toPath.split("/");
    let i = 0;
    while (i < from.length && i < to.length && from[i] === to[i]) i++;
    const parts = [];
    for (let j = i; j < from.length; j++) parts.push("..");
    for (let j = i; j < to.length; j++) parts.push(to[j]);
    return parts.join("/");
  }

  function resolveAnnotationImage(jsonRel, rawImagePath) {
    const imagePath = String(rawImagePath || "").trim().replace(/\\/g, "/");
    if (!imagePath) throw new Error("Annotation " + jsonRel + " must contain imagePath");
    if (imagePath.startsWith("/") || /^[A-Za-z]:/.test(imagePath)) {
      throw new Error("imagePath in " + jsonRel + " must be relative: " + imagePath);
    }
    const base = dirnamePosix(jsonRel) ? dirnamePosix(jsonRel).split("/") : [];
    const combined = base.concat(imagePath.split("/"));
    const stack = [];
    combined.forEach(function (part) {
      if (!part || part === ".") return;
      if (part === "..") {
        if (!stack.length) throw new Error("imagePath in " + jsonRel + " escapes the dataset folder");
        stack.pop();
      } else {
        stack.push(part);
      }
    });
    return normalizeRelPath(stack.join("/"));
  }

  function deterministicStoreZip(entries) {
    const names = Object.keys(entries).sort(utf8Compare);
    const locals = [];
    const centrals = [];
    let offset = 0;
    const dosTime = 0;
    const dosDate = ((2020 - 1980) << 9) | (1 << 5) | 1;
    names.forEach(function (name) {
      const nameBytes = textEncoder.encode(name);
      const data = entries[name];
      const crc = crc32(data);
      const local = new Uint8Array(30 + nameBytes.length);
      const ldv = new DataView(local.buffer);
      ldv.setUint32(0, 0x04034b50, true);
      ldv.setUint16(4, 20, true);
      ldv.setUint16(6, 0x0800, true);
      ldv.setUint16(8, 0, true);
      ldv.setUint16(10, dosTime, true);
      ldv.setUint16(12, dosDate, true);
      ldv.setUint32(14, crc, true);
      ldv.setUint32(18, data.length, true);
      ldv.setUint32(22, data.length, true);
      ldv.setUint16(26, nameBytes.length, true);
      ldv.setUint16(28, 0, true);
      local.set(nameBytes, 30);

      const central = new Uint8Array(46 + nameBytes.length);
      const cdv = new DataView(central.buffer);
      cdv.setUint32(0, 0x02014b50, true);
      cdv.setUint16(4, 0x0314, true);
      cdv.setUint16(6, 20, true);
      cdv.setUint16(8, 0x0800, true);
      cdv.setUint16(10, 0, true);
      cdv.setUint16(12, dosTime, true);
      cdv.setUint16(14, dosDate, true);
      cdv.setUint32(16, crc, true);
      cdv.setUint32(20, data.length, true);
      cdv.setUint32(24, data.length, true);
      cdv.setUint16(28, nameBytes.length, true);
      cdv.setUint16(30, 0, true);
      cdv.setUint16(32, 0, true);
      cdv.setUint16(34, 0, true);
      cdv.setUint16(36, 0, true);
      cdv.setUint32(38, (0o100644 << 16) >>> 0, true);
      cdv.setUint32(42, offset, true);
      central.set(nameBytes, 46);
      locals.push(local, data);
      centrals.push(central);
      offset += local.length + data.length;
    });
    const centralSize = centrals.reduce(function (sum, c) { return sum + c.length; }, 0);
    const eocd = new Uint8Array(22);
    const edv = new DataView(eocd.buffer);
    edv.setUint32(0, 0x06054b50, true);
    edv.setUint16(4, 0, true);
    edv.setUint16(6, 0, true);
    edv.setUint16(8, names.length, true);
    edv.setUint16(10, names.length, true);
    edv.setUint32(12, centralSize, true);
    edv.setUint32(16, offset, true);
    edv.setUint16(20, 0, true);
    const total = offset + centralSize + eocd.length;
    const result = new Uint8Array(total);
    let cursor = 0;
    locals.forEach(function (chunk) { result.set(chunk, cursor); cursor += chunk.length; });
    centrals.forEach(function (chunk) { result.set(chunk, cursor); cursor += chunk.length; });
    result.set(eocd, cursor);
    return result;
  }

  async function packageDatasetFiles(fileList, datasetName, metadata) {
    const files = Array.from(fileList || []);
    if (!files.length) throw new Error("Choose an annotated dataset folder first");
    const dataset = String(datasetName || "").trim();
    if (!dataset) throw new Error("dataset_name is required");
    if (dataset.length > 255) throw new Error("dataset_name is too long");
    const slug = safeSlug(dataset, 80);
    let root = null;
    const byPath = {};
    const seenLower = {};
    for (const file of files) {
      const raw = String(file.webkitRelativePath || file.name || "").replace(/\\/g, "/");
      const parts = raw.split("/");
      if (parts.length > 1) {
        if (root === null) root = parts[0];
        if (parts[0] !== root) throw new Error("All selected files must be in one folder");
        parts.shift();
      }
      const relCandidate = parts.join("/");
      if (!relCandidate) continue;
      const segs = relCandidate.split("/");
      if (segs.some(function (s) { return s.startsWith("."); })) continue;
      if (segs.slice(0, -1).some(function (s) { return IGNORED_DIRS.indexOf(s) >= 0; })) continue;
      if (relCandidate === "manifest.json") {
        throw new Error("Folder must not contain a top-level manifest.json");
      }
      const rel = normalizeRelPath(relCandidate);
      const lower = rel.toLowerCase();
      if (seenLower[lower]) throw new Error("Duplicate file path: " + rel);
      seenLower[lower] = rel;
      const bytes = new Uint8Array(await file.arrayBuffer());
      byPath[rel] = bytes;
    }
    const imageRels = [];
    const annotationRels = [];
    Object.keys(byPath).forEach(function (rel) {
      const lower = rel.toLowerCase();
      const ext = lower.slice(lower.lastIndexOf("."));
      if (lower.endsWith(".json")) annotationRels.push(rel);
      else if (IMAGE_EXTENSIONS.indexOf(ext) >= 0) imageRels.push(rel);
      else throw new Error("Unsupported dataset file (images and labelme .json only): " + rel);
    });
    imageRels.sort(utf8Compare);
    annotationRels.sort(utf8Compare);
    if (!imageRels.length) throw new Error("Dataset contains no image files");
    if (!annotationRels.length) throw new Error("Dataset contains no labelme annotation JSON files");

    const zipEntries = {};
    const filesManifest = [];
    for (const rel of imageRels) {
      const data = byPath[rel];
      const arc = slug + "/" + rel;
      zipEntries[arc] = data;
      filesManifest.push({
        path: rel,
        archive_path: arc,
        kind: "image",
        size: data.length,
        sha256: await sha256Hex(data),
      });
    }
    for (const rel of annotationRels) {
      let parsed;
      try {
        parsed = JSON.parse(textDecoder.decode(byPath[rel]));
      } catch (e) {
        throw new Error("Invalid annotation JSON " + rel + ": " + e.message);
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) || !Array.isArray(parsed.shapes)) {
        throw new Error("Annotation JSON " + rel + " must contain a shapes list");
      }
      if (typeof parsed.imagePath !== "string" || !parsed.imagePath.trim()) {
        throw new Error("Annotation JSON " + rel + " must contain imagePath");
      }
      const imageRel = resolveAnnotationImage(rel, parsed.imagePath);
      if (!byPath[imageRel] || imageRels.indexOf(imageRel) < 0) {
        throw new Error("Annotation " + rel + " references missing image '" + parsed.imagePath + "'");
      }
      const rewritten = Object.assign({}, parsed, {
        imagePath: relativePosix(dirnamePosix(rel), imageRel),
      });
      const data = textEncoder.encode(stableJson(rewritten, false));
      const arc = slug + "/" + rel;
      zipEntries[arc] = data;
      filesManifest.push({
        path: rel,
        archive_path: arc,
        kind: "annotation",
        size: data.length,
        sha256: await sha256Hex(data),
      });
    }
    const manifest = {
      format: "labelme-dataset-v1",
      dataset_name: dataset,
      dataset_slug: slug,
      folder: slug,
      image_count: imageRels.length,
      annotation_count: annotationRels.length,
      file_count: imageRels.length + annotationRels.length,
      metadata: metadata && typeof metadata === "object" ? metadata : {},
      files: filesManifest,
    };
    zipEntries["manifest.json"] = textEncoder.encode(stableJson(manifest, true));
    return {
      zip: deterministicStoreZip(zipEntries),
      image_count: imageRels.length,
      annotation_count: annotationRels.length,
      file_count: imageRels.length + annotationRels.length,
      dataset_slug: slug,
    };
  }

  async function uploadPackagedDataset(zipBytes, body, progress) {
    const limits = await api("/api/annotator/upload-batches/limits");
    const maxPart = Math.max(
      1,
      Math.min(
        Number(limits.recommended_part_bytes || limits.max_part_bytes || 1048576),
        Number(limits.max_part_bytes || 8388608)
      )
    );
    const chunks = [];
    for (let offset = 0; offset < zipBytes.length; offset += maxPart) {
      chunks.push(zipBytes.slice(offset, offset + maxPart));
    }
    if (!chunks.length) throw new Error("Dataset package is empty");
    let batch = null;
    try {
      batch = await api("/api/annotator/upload-batches", {
        method: "POST",
        body: {
          project_id: body.project_id,
          date: body.date,
          dataset_name: body.dataset_name,
          frames_total: body.frames_total,
          frames_done: body.frames_done,
        },
      });
    } catch (err) {
      if (err.status !== 409) throw err;
      const existing = await api("/api/annotator/upload-batches");
      const matches = existing.filter(function (b) {
        return b.project_id === body.project_id && b.date === body.date && b.dataset_name === body.dataset_name;
      });
      const candidate = matches.length ? matches[0] : null;
      if (!candidate || ["partial", "complete"].indexOf(candidate.status) < 0) {
        throw new Error("An upload batch already exists for this project/date/dataset (status: " +
          (candidate ? candidate.status : "unknown") + "). Create a new version after rejection.");
      }
      batch = candidate;
    }
    const batchId = batch.id;
    const existingParts = {};
    (batch.parts || []).forEach(function (p) { existingParts[Number(p.part_number)] = p; });
    for (let i = 0; i < chunks.length; i++) {
      const partNumber = i + 1;
      const chunk = chunks[i];
      const sha = await sha256Hex(chunk);
      const old = existingParts[partNumber];
      if (old) {
        if (old.sha256 === sha && Number(old.size) === chunk.length) continue;
        throw new Error("Existing upload part " + partNumber + " conflicts with this package");
      }
      if (progress) progress(i, chunks.length, "Uploading part " + partNumber + "/" + chunks.length);
      const info = await api("/api/annotator/upload-batches/" + batchId + "/parts/url", {
        method: "POST",
        body: { part_number: partNumber, size: chunk.length, sha256: sha },
      });
      const putResp = await fetch(info.upload_url, {
        method: "PUT",
        headers: { "Content-Type": "application/octet-stream" },
        body: chunk,
      });
      if (!putResp.ok) {
        throw new Error("Part upload failed (HTTP " + putResp.status + "). Check storage CORS for this origin.");
      }
      await api("/api/annotator/upload-batches/" + batchId + "/parts/register", {
        method: "POST",
        body: {
          part_number: partNumber,
          object_key: info.object_key,
          size: chunk.length,
          sha256: sha,
          frames_total: 0,
          frames_done: 0,
          manifest: { client: "dashboard", part_number: partNumber },
          idempotency_key: "dash-" + batchId + "-" + partNumber + "-" + sha.slice(0, 12),
        },
      });
    }
    if (progress) progress(chunks.length, chunks.length, "Merging and submitting on server...");
    const completed = await api("/api/annotator/upload-batches/" + batchId + "/complete", {
      method: "POST",
      body: {
        frames_total: body.frames_total,
        frames_done: body.frames_done,
        manifest: {
          source: "dashboard",
          client: "dashboard",
          annotator_email: state.user ? state.user.email : null,
          frames_total: body.frames_total,
          frames_done: body.frames_done,
        },
      },
    });
    if (completed.status === "complete") {
      return await api("/api/annotator/upload-batches/" + batchId + "/submit", { method: "POST" });
    }
    return completed;
  }

  window.Platform = {
    api,
    setSession,
    logout,
    requireRole,
    requireAnyRole,
    renderNav,
    launchLabelme,
    esc,
    badge,
    fmtDate,
    toast,
    startPolling,
    downloadBlob,
    sha256Hex,
    packageDatasetFiles,
    uploadPackagedDataset,
    get token() {
      return state.token;
    },
    get user() {
      return state.user;
    },
  };
})();
