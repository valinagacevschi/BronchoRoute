// Changes: cover the release tag and package version check.
"use strict";

const assert = require("node:assert/strict");
const { execFileSync, spawnSync } = require("node:child_process");
const path = require("node:path");
const test = require("node:test");
const { checkReleaseTag } = require("./scripts/check-release-tag");

const script = path.join(__dirname, "scripts", "check-release-tag.js");
const version = require("./package.json").version;

test("tag must equal v + version", () => {
  assert.equal(checkReleaseTag("v0.1.3", "0.1.3").ok, true);
  assert.equal(checkReleaseTag("v0.1.3-rc1", "0.1.3-rc1").ok, true);
  assert.equal(checkReleaseTag("v0.1.4", "0.1.3").ok, false);
  assert.equal(checkReleaseTag("0.1.3", "0.1.3").ok, false);
  assert.equal(checkReleaseTag("v0.1.3-rc1", "0.1.3").ok, false);
  assert.equal(checkReleaseTag("", "0.1.3").ok, false);
  assert.equal(checkReleaseTag("v0.1.3", "").ok, false);
  assert.match(checkReleaseTag("v9.9.9", "0.1.3").message, /expected v0\.1\.3/);
});

test("CLI exits 0 on match and 1 on mismatch", () => {
  const out = execFileSync("node", [script, `v${version}`], { encoding: "utf8" });
  assert.match(out, /matches/);
  const bad = spawnSync("node", [script, "v0.0.0-nope"], { encoding: "utf8" });
  assert.equal(bad.status, 1);
  assert.match(bad.stderr, /does not match/);
});
