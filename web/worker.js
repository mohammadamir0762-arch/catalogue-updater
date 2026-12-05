/* Background worker: runs the Python engine (catalog_sync) inside the browser with Pyodide.
   The page sends files as bytes; nothing is uploaded anywhere. */
"use strict";

let py = null;
let api = null;
let ready = null;
let lastRunDir = null;

function status(state, text) {
  self.postMessage({ type: "status", state, text });
}

function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

async function init(msg) {
  status("loading", "Downloading the Python engine (first time only)…");
  importScripts(msg.pyodideUrl + "pyodide.js");
  py = await loadPyodide({ indexURL: msg.pyodideUrl, stdout: () => {}, stderr: (t) => console.warn(t) });

  status("loading", "Installing the catalogue engine…");
  const FS = py.FS;
  FS.mkdirTree("/app/catalog_sync");
  FS.mkdirTree("/app/wheels");
  for (const [path, text] of Object.entries(msg.python)) FS.writeFile("/app/" + path, text);
  FS.writeFile("/app/config.toml", msg.config);
  for (const [name, b64] of Object.entries(msg.wheels)) FS.writeFile("/app/wheels/" + name, b64ToBytes(b64));
  try {
    await py.loadPackage("xlrd", { messageCallback: () => {} }); // only for genuine old-format .xls files
  } catch (err) {
    console.warn("xlrd not loaded:", err);
  }
  py.runPython(`
import sys, zipfile, pathlib
for whl in sorted(pathlib.Path("/app/wheels").glob("*.whl")):
    zipfile.ZipFile(whl).extractall("/app/site")
sys.path[:0] = ["/app/site", "/app"]
import catalog_sync.web
`);
  api = py.pyimport("catalog_sync.web");
  const info = JSON.parse(py.runPython(
    `import json, sys, catalog_sync, catalog_sync.fuzzy as f; json.dumps({"python": sys.version.split()[0], ` +
    `"version": catalog_sync.__version__, "backend": f.BACKEND})`));
  status("ready", `Engine ready · Python ${info.python} in your browser`);
  return info;
}

function writeInput(dir, file) {
  py.FS.mkdirTree(dir);
  const path = `${dir}/${file.name.replace(/[\\/]/g, "_")}`;
  py.FS.writeFile(path, new Uint8Array(file.bytes));
  return path;
}

function removeDir(dir) {
  if (dir) py.runPython(`import shutil; shutil.rmtree(${JSON.stringify(dir)}, ignore_errors=True)`);
}

const handlers = {
  run(msg) {
    const dir = `/work/run${msg.id}`;
    const products = writeInput(dir + "/products", msg.products);
    const farmer = writeInput(dir + "/farmer", msg.farmer);
    const out = JSON.parse(api.run_json(products, farmer, dir, msg.mappings || "", msg.options.stock_mode,
                                        Number(msg.options.max_price_change_pct), JSON.stringify(msg.options.columns || {})));
    if (out.ok) {
      out.downloads = {};
      for (const [key, path] of Object.entries(out.files)) {
        if (path) out.downloads[key] = { name: path.split("/").pop(), bytes: py.FS.readFile(path) };
      }
    }
    removeDir(lastRunDir);
    lastRunDir = dir;
    return out;
  },
  load(msg) {
    const dir = `/work/catalogue${msg.id}`;
    const out = JSON.parse(api.load_catalogue_json(writeInput(dir, msg.products), JSON.stringify(msg.columns || {})));
    removeDir(dir);
    return out;
  },
  search(msg) {
    return JSON.parse(api.search_json(msg.query, Number(msg.farmer_row) || 0));
  },
  try(msg) {
    return JSON.parse(api.try_name_json(msg.name, msg.unit || "", Number(msg.pack_size) || 0, msg.category || ""));
  },
};

self.onmessage = async (event) => {
  const msg = event.data;
  try {
    let data;
    if (msg.type === "init") {
      ready = init(msg);
      data = await ready;
    } else {
      await ready;
      data = handlers[msg.type](msg);
    }
    self.postMessage({ type: "result", id: msg.id, data });
  } catch (err) {
    if (msg.type === "init") status("error", "The engine could not start: " + (err && err.message ? err.message : err));
    self.postMessage({ type: "error", id: msg.id, message: String(err && err.message ? err.message : err) });
  }
};
