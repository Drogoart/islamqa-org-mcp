#!/usr/bin/env node
/**
 * npx entry point.
 *
 * The server itself is Python. This wrapper exists so that MCP clients whose
 * config examples all assume `npx` can run it without a separate install step:
 * it hands off to `uvx`, which fetches the package into an isolated,
 * cached environment and runs it.
 *
 * stdio is inherited untouched — this process must stay transparent, because
 * the MCP protocol is speaking over it.
 */

import { spawn, spawnSync } from "node:child_process";
import process from "node:process";

// Where uvx should get the package from. Override to run a fork, a branch, or
// a local checkout:
//   ISLAMQA_MCP_SPEC="git+https://github.com/you/fork@my-branch"
//   ISLAMQA_MCP_SPEC="/path/to/local/checkout"
const SPEC =
  process.env.ISLAMQA_MCP_SPEC ||
  "git+https://github.com/RealYusufIsmail/islamqa-org-mcp";

const UV_INSTALL_HELP = `
islamqa-mcp needs uv, which runs the Python server in an isolated environment.

  macOS / Linux   curl -LsSf https://astral.sh/uv/install.sh | sh
  Windows         powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
  Homebrew        brew install uv

Then run this command again. See https://docs.astral.sh/uv/ for details.
`;

function has(command) {
  const probe = spawnSync(command, ["--version"], { stdio: "ignore" });
  return !probe.error && probe.status === 0;
}

// `uvx` is the standalone shim; `uv tool run` is the same thing via uv itself.
// Prefer whichever exists so a partial install still works.
function resolveRunner() {
  if (has("uvx")) return { command: "uvx", leading: [] };
  if (has("uv")) return { command: "uv", leading: ["tool", "run"] };
  return null;
}

const runner = resolveRunner();
if (!runner) {
  process.stderr.write(UV_INSTALL_HELP);
  process.exit(1);
}

const args = [
  ...runner.leading,
  "--from",
  SPEC,
  "islamqa-mcp",
  ...process.argv.slice(2),
];

const child = spawn(runner.command, args, { stdio: "inherit" });

// Pass signals through so the client can shut the server down cleanly.
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => child.kill(signal));
}

child.on("error", (error) => {
  process.stderr.write(`Failed to start ${runner.command}: ${error.message}\n`);
  process.exit(1);
});

child.on("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
  } else {
    process.exit(code ?? 0);
  }
});
