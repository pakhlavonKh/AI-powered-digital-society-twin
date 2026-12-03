import { spawn } from "node:child_process";
import net from "node:net";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const nextBin = require.resolve("next/dist/bin/next");

const [mode = "start", ...extraArgs] = process.argv.slice(2);
const host = "127.0.0.1";

function hasExplicitPort(args) {
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === "--port" || args[i] === "-p" || args[i].startsWith("--port=")) {
      return true;
    }
  }
  return Boolean(process.env.PORT && String(process.env.PORT).trim());
}

function canListen(port) {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.unref();
    srv.once("error", () => resolve(false));
    srv.listen(port, host, () => {
      srv.close(() => resolve(true));
    });
  });
}

async function pickPort() {
  if (hasExplicitPort(extraArgs)) {
    return process.env.PORT ? Number(process.env.PORT) : null;
  }
  const candidates = [3000, 3100, 3101, 3102, 4000, 8080];
  for (const port of candidates) {
    if (await canListen(port)) {
      if (port !== 3000) {
        console.warn(
          `[societytwin] Port 3000 could not be bound on ${host} (reserved by Windows or already in use); using http://${host}:${port} instead.`,
        );
      }
      return port;
    }
  }
  return 0;
}

const port = await pickPort();
const args = [nextBin, mode, "--hostname", host];
if (port !== null) {
  args.push("--port", String(port));
}
args.push(...extraArgs);

const child = spawn(process.execPath, args, {
  stdio: "inherit",
  env: process.env,
});

child.on("exit", (code, signal) => {
  if (signal) process.kill(process.pid, signal);
  process.exit(code ?? 0);
});
