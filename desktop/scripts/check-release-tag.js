// Changes: release tag must equal "v" + desktop/package.json version.
"use strict";

function checkReleaseTag(tag, version) {
  if (typeof tag !== "string" || tag === "") {
    return { ok: false, message: "release tag is empty" };
  }
  if (typeof version !== "string" || version === "") {
    return { ok: false, message: "package.json version is empty" };
  }
  const expected = `v${version}`;
  if (tag !== expected) {
    return {
      ok: false,
      message: `tag ${tag} does not match desktop/package.json version ${version} (expected ${expected})`,
    };
  }
  return { ok: true, message: `tag ${tag} matches version ${version}` };
}

if (require.main === module) {
  const tag = process.argv[2] || process.env.GITHUB_REF_NAME || "";
  const result = checkReleaseTag(tag, require("../package.json").version);
  if (!result.ok) {
    process.stderr.write(`error: ${result.message}\n`);
    process.exit(1);
  }
  process.stdout.write(`${result.message}\n`);
}

module.exports = { checkReleaseTag };
