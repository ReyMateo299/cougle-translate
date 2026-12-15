#!/usr/bin/env node
import * as path from "node:path";
import { App } from "aws-cdk-lib";
import { DeciderEndpointStack } from "../lib/decider-endpoint-stack";
import { DecisionServiceStack } from "../lib/decision-service-stack";
import { dlcImageUri, namesFor } from "../lib/naming";

const app = new App();
const ctx = (key: string) => app.node.tryGetContext(key);
const account = process.env.CDK_DEFAULT_ACCOUNT;
const profile = process.env.AWS_PROFILE;
const offlineSynth = process.env.CDK_OFFLINE_SYNTH === "1" && account === "111122223333";
// Optional per-machine block list (e.g. a personal account): DISALLOWED_ACCOUNT_IDS=111,222
const DISALLOWED_ACCOUNTS = (process.env.DISALLOWED_ACCOUNT_IDS ?? "").split(",").map((a) => a.trim()).filter(Boolean);
if (account && DISALLOWED_ACCOUNTS.includes(account)) {
  throw new Error(`Account ${account}: this account is not allowed for this project. Switch AWS_PROFILE to the team profile.`);
}
if (!offlineSynth && (!profile || profile === "default")) {
  throw new Error("export AWS_PROFILE=<team profile> AWS_REGION=us-east-1 first (never the default profile)");
}
if (!account) throw new Error("No AWS account: export AWS_PROFILE=<team profile> first");
const teamAccount = String(ctx("team_account_id") || process.env.TEAM_ACCOUNT_ID || "");
if (!offlineSynth && !teamAccount) {
  throw new Error("No team account pin: export TEAM_ACCOUNT_ID=<team account id> or pass -c team_account_id=<team account id>");
}
if (!offlineSynth && account !== teamAccount) {
  throw new Error(`Account ${account} is not the team account ${teamAccount}. Wrong AWS_PROFILE?`);
}
const region = process.env.CDK_DEFAULT_REGION ?? "us-east-1";
if (region !== "us-east-1") throw new Error(`Region must be us-east-1, not ${region}`);

const env = { account, region };
const names = namesFor(ctx("project"), ctx("environment"));
const imageUri = dlcImageUri(region, ctx("dlc_image_tag"));

new DeciderEndpointStack(app, names.endpointStackName, {
  env, names, imageUri,
  model: ctx("model"),
  modelRevision: ctx("model_revision"),
  instanceType: ctx("instance_type"),
});

new DecisionServiceStack(app, names.serviceStackName, {
  env, names, imageUri,
  repoRoot: path.join(__dirname, "..", ".."),
  model: ctx("model"),
  modelRevision: ctx("model_revision"),
  modelDataUri: names.modelDataUri(account, ctx("model_revision")),
  seedVersion: ctx("seed_version"),
  bedrockModelId: ctx("bedrock_model_id"),
  bedrockActions: ctx("bedrock_actions"),
  recallTarget: Number(ctx("recall_target")),
  faTarget: Number(ctx("fa_target")),
  maxAttempts: Number(ctx("max_attempts")),
  alarmCooldownHours: Number(ctx("alarm_cooldown_hours")),
  disagreementThreshold: Number(ctx("disagreement_threshold")),
  flagRateThreshold: Number(ctx("flag_rate_threshold")),
  minJudged: Number(ctx("min_judged")),
  purge: String(ctx("purge")) === "true",
});
