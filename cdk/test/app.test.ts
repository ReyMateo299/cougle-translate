import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import * as path from "node:path";

// Runs bin/app.ts with a controlled environment. Every case here throws before any stack is built,
// so nothing is bundled and no AWS call is made.
function runApp(env: Record<string, string>) {
  const clean = { ...process.env };
  for (const k of ["TEAM_ACCOUNT_ID", "CDK_CONTEXT_JSON", "CDK_OFFLINE_SYNTH", "AWS_PROFILE", "CDK_DEFAULT_ACCOUNT"]) delete clean[k];
  const r = spawnSync(process.execPath, ["--import", "tsx", path.join(__dirname, "..", "bin", "app.ts")], {
    env: { ...clean, CDK_DEFAULT_REGION: "us-east-1", ...env }, encoding: "utf8",
  });
  return { status: r.status, stderr: r.stderr };
}

test("app refuses to run without a team account pin", () => {
  const r = runApp({ AWS_PROFILE: "team", CDK_DEFAULT_ACCOUNT: "999988887777" });
  assert.notEqual(r.status, 0);
  assert.match(r.stderr, /export TEAM_ACCOUNT_ID=<team account id>/);
});

test("app refuses an account that is not the team account (env or -c)", () => {
  const viaEnv = runApp({ AWS_PROFILE: "team", CDK_DEFAULT_ACCOUNT: "999988887777", TEAM_ACCOUNT_ID: "444455556666" });
  assert.notEqual(viaEnv.status, 0);
  assert.match(viaEnv.stderr, /not the team account/);
  const viaContext = runApp({ AWS_PROFILE: "team", CDK_DEFAULT_ACCOUNT: "999988887777",
    CDK_CONTEXT_JSON: JSON.stringify({ team_account_id: "444455556666" }) });
  assert.notEqual(viaContext.status, 0);
  assert.match(viaContext.stderr, /not the team account/);
});

test("app always refuses the disallowed account, even when pinned to it", () => {
  const r = runApp({ AWS_PROFILE: "team", CDK_DEFAULT_ACCOUNT: "777766665555", TEAM_ACCOUNT_ID: "777766665555",
    DISALLOWED_ACCOUNT_IDS: "123412341234, 777766665555" });
  assert.notEqual(r.status, 0);
  assert.match(r.stderr, /this account is not allowed for this project/);
});
