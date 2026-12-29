import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { Writable } from "node:stream";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";
import { analyzeCommits } from "@semantic-release/commit-analyzer";
import { generateNotes } from "@semantic-release/release-notes-generator";
import semanticRelease from "semantic-release";
import config from "../release.config.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const analyzer = config.plugins.find(([name]) => name === "@semantic-release/commit-analyzer")[1];
const notes = config.plugins.find(([name]) => name === "@semantic-release/release-notes-generator")[1];
const logger = { log() {}, error() {}, warn() {}, success() {} };
const sink = new Writable({ write(_chunk, _encoding, done) { done(); } });

for (const [message, expected] of [
  ["fix: handle interrupted installs", "patch"],
  ["feat: support another Resolve layout", "patch"],
  ["perf: speed up installation checks", "patch"],
  ["feat!: require a new runtime", "minor"],
  ["fix!: change backup layout", "minor"],
  ["fix: change backup layout\n\nBREAKING CHANGE: migrate existing backups", "minor"],
  ["docs: clarify installation", null],
  ["chore: update tooling", null],
]) {
  test(`version decision: ${message.split("\n")[0]}`, async () => {
    assert.equal(await analyzeCommits(analyzer, {
      commits: [{ message, hash: "0123456789abcdef" }], logger, cwd: root,
    }), expected);
  });
}

test("release notes describe features and fixes", async () => {
  const generated = await generateNotes(notes, {
    cwd: root, logger,
    options: { repositoryUrl: "https://github.com/digikwal/resolve-aacfix.git" },
    commits: [
      { message: "feat: repair older AAC installations", hash: "1111111111111111111111111111111111111111" },
      { message: "fix: validate library loading", hash: "2222222222222222222222222222222222222222" },
    ],
    lastRelease: { gitTag: "v1.0.0" },
    nextRelease: { version: "1.0.1", gitTag: "v1.0.1" },
  });
  assert.match(generated, /repair older AAC installations/);
  assert.match(generated, /validate library loading/);
});

test("the packaging hook rejects shell text as a version", () => {
  const result = spawnSync(join(root, "scripts/prepare-release.sh"), ["1.2.3; exit 0"], {
    encoding: "utf8",
  });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /invalid release version/);
});

// Exercise the real semantic-release lifecycle against a local, temporary bare
// Git repository. This test never pushes to GitHub or calls its publishing API.
async function localRelease(failPrepare, breaking = false) {
  const expectedVersion = breaking ? "1.1.0" : "1.0.1";
  const directory = await mkdtemp(join(tmpdir(), "aac-release-test-"));
  const remote = join(directory, "origin.git");
  const work = join(directory, "work");
  const signingKey = join(directory, "fixture-signing-key");
  const editor = join(directory, "tag-editor.sh");
  const git = (...args) => execFileSync("git", args, {
    cwd: directory, stdio: "pipe", timeout: 10000,
  });
  try {
    git("init", "--bare", "--initial-branch=master", remote);
    git("init", "--initial-branch=master", work);
    const command = (...args) => git("-C", work, ...args);
    command("config", "user.name", "Release Test");
    command("config", "user.email", "release-test@example.invalid");
    // Supply a disposable key for developer machines requiring SSH-signed
    // commits. No real repository configuration or signing key is changed.
    execFileSync("ssh-keygen", ["-q", "-t", "ed25519", "-N", "", "-f", signingKey]);
    command("config", "gpg.format", "ssh");
    command("config", "user.signingkey", signingKey);
    await writeFile(editor, '#!/bin/sh\nprintf "%s\\n" "Release test fixture" > "$1"\n',
      { mode: 0o755 });
    command("config", "core.editor", editor);
    command("remote", "add", "origin", pathToFileURL(remote).href);
    command("commit", "--allow-empty", "-m", "chore: initial fixture");
    command("tag", "-m", "Initial test release", "v1.0.0");
    command("push", "-u", "origin", "master", "--tags");
    command("commit", "--allow-empty", "-m", "feat: package verified AAC support");
    if (breaking) {
      command("commit", "--allow-empty", "-m", "fix!: change the required runtime");
    }
    command("push", "origin", "master");
    const stages = [];
    let failure;
    let result;
    try {
      result = await semanticRelease({
        noCi: true,
        branches: config.branches,
        tagFormat: config.tagFormat,
        repositoryUrl: pathToFileURL(remote).href,
        plugins: [
          ["@semantic-release/commit-analyzer", analyzer],
          {
            generateNotes: async () => "Local lifecycle test",
            prepare: async () => {
              stages.push("prepare");
              if (failPrepare) throw new Error("package smoke test failed");
              await writeFile(join(work, "verified.txt"), "package verified");
            },
            publish: async () => {
              stages.push("publish");
              assert.equal(await readFile(join(work, "verified.txt"), "utf8"), "package verified");
              return { name: "local fixture", url: pathToFileURL(remote).href };
            },
          },
        ],
      }, {
        cwd: work, stdout: sink, stderr: sink,
        env: { PATH: process.env.PATH, HOME: process.env.HOME, CI: "false" },
      });
    } catch (error) {
      failure = error;
    }
    const tags = git("--git-dir", remote, "tag", "--list").toString();
    if (failPrepare) {
      assert.match(String(failure), /package smoke test failed/);
      assert.deepEqual(stages, ["prepare"]);
      assert.equal(tags.trim(), "v1.0.0");
    } else {
      if (failure) throw failure;
      assert.equal(result.nextRelease.version, expectedVersion);
      assert.deepEqual(stages, ["prepare", "publish"]);
      assert.ok(tags.split("\n").includes(`v${expectedVersion}`));
    }
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

test("a failed package smoke test prevents release tags and publication",
  { timeout: 30000 }, () => localRelease(true));
test("successful preparation creates the version tag before publication",
  { timeout: 30000 }, () => localRelease(false));
test("a breaking fix takes precedence over features and increments the minor version",
  { timeout: 30000 }, () => localRelease(false, true));
