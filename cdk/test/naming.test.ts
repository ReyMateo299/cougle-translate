import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import * as path from "node:path";
import { dlcImageUri, namesFor } from "../lib/naming";

test("names derive from project and environment", () => {
  const n = namesFor("cougle-translate", "dev");
  assert.equal(n.endpointName, "cougle-translate-dev-decider");
  assert.equal(n.endpointStackName, "cougle-translate-dev-decider-endpoint");
  assert.equal(n.serviceStackName, "cougle-translate-dev-decision-service");
  assert.equal(n.groupName, "cougle-translate-dev-decision-prompts");
  assert.equal(n.livePromptParam, "/cougle-translate/dev/decision/live-prompt-version");
  assert.equal(n.stateMachineName, "cougle-translate-dev-revision");
  assert.equal(n.modelDataUri("111122223333", "main"),
    "s3://cougle-translate-dev-decider-models-111122223333/cougle-translate-dev-decider/main/");
  assert.equal(n.serviceBucketName("111122223333"), "cougle-translate-dev-decision-111122223333");
});

test("DLC image uri for us-east-1", () => {
  assert.equal(dlcImageUri("us-east-1", "serve-sagemaker-cuda-v1"),
    "763104351884.dkr.ecr.us-east-1.amazonaws.com/strands-decider:serve-sagemaker-cuda-v1");
  assert.throws(() => dlcImageUri("xx-nowhere-1", "t"));
});

test("no hardcoded project-environment name in lib/", () => {
  const dir = path.join(__dirname, "..", "lib");
  for (const f of readdirSync(dir)) {
    assert.ok(!readFileSync(path.join(dir, f), "utf8").includes("cougle-translate-dev"), f);
  }
});
