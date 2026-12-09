const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag, text = "") {
    this.tag = tag;
    this.textContent = text;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
    this.files = [];
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  reset() { this.wasReset = true; }
}
class FormData {
  constructor() { this.values = new Map(); }
  append(name, value) { this.values.set(name, value); }
}

(async () => {
  const source = fs.readFileSync(path.join(__dirname, "preview.js"), "utf8");
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, new Element("div"));
    return elements.get(id);
  };
  const calls = [];
  const original = {documents: [{id: "FIRST", title: "<b>Not HTML</b>"}, {id: "SECOND", title: "Second"}],
    revision: "initial", agentVersion: "1"};
  const updated = {...original, revision: "updated", agentVersion: "2"};
  const context = vm.createContext({
    knowledgeBusy: false, knowledgeCatalog: undefined, controller: {},
    FormData,
    document: {getElementById: get, querySelector: () => ({content: "csrf-test-token"})},
    element: (tag, text) => new Element(tag, text),
    window: {confirm: () => true},
    api: async (route, body, method) => {
      calls.push({route, body, method});
      return route === "/api/knowledge" ? original : updated;
    },
    fetch: async (route, options) => {
      calls.push({route, options});
      return {ok: true, json: async () => updated};
    }
  });
  const start = source.indexOf("function renderKnowledge()");
  const end = source.indexOf("const sqlReleaseMajors", start);
  assert.ok(start >= 0 && end > start);
  vm.runInContext(source.slice(start, end), context);
  await context.refreshKnowledge();
  assert.equal(get("knowledge-upload").disabled, false);
  assert.equal(get("knowledge-list").children[0].children[0].children[0].textContent, "<b>Not HTML</b>");
  assert.equal(get("knowledge-list").children[0].children[1].href, "/knowledge/FIRST");

  const form = get("knowledge-upload-form");
  const file = {size: 20, name: "FIRST.md"};
  get("knowledge-file").files = [file];
  get("knowledge-overwrite").checked = true;
  form.listeners.submit({preventDefault() {}});
  await new Promise(setImmediate);
  const upload = calls.at(-1);
  assert.equal(upload.options.method, "POST");
  assert.equal(upload.options.headers["X-CSRF-Token"], "csrf-test-token");
  assert.equal(upload.options.headers["Content-Type"], undefined, "Browser must supply the multipart boundary");
  assert.equal(upload.options.body.values.get("file"), file);
  assert.equal(upload.options.body.values.get("overwrite"), "true");
  assert.equal(upload.options.body.values.get("revision"), "initial");
  assert.equal(form.wasReset, true);
  assert.match(get("knowledge-status").textContent, /agent v2/);

  get("knowledge-list").children[0].children[2].listeners.click();
  await new Promise(setImmediate);
  const deletion = calls.at(-1);
  assert.equal(deletion.route, "/api/knowledge/FIRST");
  assert.equal(deletion.method, "DELETE");
  assert.equal(deletion.body.revision, "updated");

  context.fetch = async () => ({ok: false, json: async () => ({error: "Foundry denied this change."})});
  form.wasReset = false;
  await context.changeKnowledge("/api/knowledge", new FormData(), "POST");
  assert.match(get("knowledge-status").textContent, /Foundry denied/);
  assert.equal(context.knowledgeCatalog.revision, "updated", "Failed updates must retain the active catalog");
  assert.equal(form.wasReset, false, "Retain the selected upload so an uncertain update can be retried");
  assert.equal(get("knowledge-upload").disabled, false);

  const before = calls.length;
  get("knowledge-file").files = [{size: 64 * 1024 + 1}];
  form.listeners.submit({preventDefault() {}});
  assert.equal(calls.length, before);
  assert.match(get("knowledge-status").textContent, /64 KiB/);

  context.knowledgeCatalog = {...updated, documents: [updated.documents[0]]};
  context.renderKnowledge();
  assert.equal(get("knowledge-list").children[0].children[2].disabled, true, "Keep at least one document");
  console.log("Knowledge upload, overwrite, deletion and failure-state DOM tests passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });
