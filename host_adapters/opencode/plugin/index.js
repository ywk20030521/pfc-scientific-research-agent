import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HOST = "opencode";
const PLUGIN_ID = "pfc-scientific-research-agent";
const TIMEOUT_MS = 15000;
const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url));

const gates = new Map();

function findPfcRoot() {
  let directory = PLUGIN_DIR;
  for (let depth = 0; depth < 4; depth += 1) {
    const candidate = join(directory, "pfc");
    if (existsSync(join(candidate, "hooks", ".pfc_hook_install.json"))) {
      return candidate;
    }
    directory = resolve(directory, "..");
  }
  return null;
}

function loadRecord() {
  const pfcRoot = findPfcRoot();
  if (!pfcRoot) return null;
  try {
    const record = JSON.parse(
      readFileSync(join(pfcRoot, "hooks", ".pfc_hook_install.json"), "utf8"),
    );
    if (record.host !== HOST || record.plugin_id !== PLUGIN_ID) return null;
    return record;
  } catch {
    return null;
  }
}

function runHook(event, payload, projectDirectory) {
  const record = loadRecord();
  if (!record) return Promise.resolve(null);
  const launcher = join(record.layout_root, record.launcher);
  return new Promise((settle) => {
    let child;
    let timer;
    let stdout = "";
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      settle(value);
    };
    try {
      child = spawn(
        record.python_executable,
        ["-I", "-X", "utf8", launcher, event, HOST],
        {
          cwd: record.layout_root,
          env: {
            ...process.env,
            OPENCODE_PROJECT_DIR: projectDirectory,
          },
          stdio: ["pipe", "pipe", "pipe"],
          windowsHide: true,
        },
      );
    } catch {
      finish(null);
      return;
    }
    timer = setTimeout(() => {
      try {
        child.kill();
      } catch {
        // The child may have exited already.
      }
      finish(null);
    }, TIMEOUT_MS);
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk) => {
      stdout += chunk;
    });
    child.on("error", () => finish(null));
    child.on("close", (code) => {
      if (code !== 0) {
        finish(null);
        return;
      }
      try {
        finish(JSON.parse(stdout.trim()));
      } catch {
        finish(null);
      }
    });
    try {
      child.stdin.end(JSON.stringify(payload ?? {}));
    } catch {
      finish(null);
    }
  });
}

function appendSystem(event, text) {
  if (typeof text !== "string" || !text.trim()) return;
  if (!Array.isArray(event?.system)) return;
  if (event.system.some((part) => part?.text === text)) return;
  event.system.push({ type: "text", text });
}

export default {
  id: "pfc-opencode",
  async setup(ctx) {
    const directory = ctx?.location?.directory || process.cwd();
    void runHook("SessionStart", { source: "startup" }, directory);

    ctx.session.hook("prompt", async (event) => {
      const prompt = typeof event?.prompt?.text === "string" ? event.prompt.text : "";
      const sessionID = event?.sessionID || null;
      const result = await runHook(
        "UserPromptSubmit",
        { prompt, user_prompt: prompt, session_id: sessionID },
        directory,
      );
      const context = result?.hookSpecificOutput?.additionalContext;
      if (sessionID && typeof context === "string" && context.trim()) {
        gates.set(sessionID, context);
      }
    });

    ctx.session.hook("context", async (event) => {
      const sessionID = event?.sessionID;
      if (!sessionID) return;
      appendSystem(event, gates.get(sessionID));
      const stop = await runHook(
        "Stop",
        { session_id: sessionID, sessionID },
        directory,
      );
      if (stop?.decision === "block") {
        appendSystem(event, stop.reason);
      }
    });
  },
};
