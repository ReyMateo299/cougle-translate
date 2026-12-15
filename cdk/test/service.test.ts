import { test } from "node:test";
import assert from "node:assert/strict";
import * as path from "node:path";
import { App } from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import { DecisionServiceStack } from "../lib/decision-service-stack";
import { dlcImageUri, namesFor } from "../lib/naming";

const names = namesFor("cougle-translate", "dev");

function template(purge = false) {
  const app = new App({ context: { "aws:cdk:bundling-stacks": [] } });
  const stack = new DecisionServiceStack(app, "S", {
    env: { account: "111122223333", region: "us-east-1" },
    names,
    repoRoot: path.join(__dirname, "..", ".."),
    imageUri: dlcImageUri("us-east-1", "serve-sagemaker-cuda-v1"),
    modelDataUri: names.modelDataUri("111122223333", "main"),
    seedVersion: "v2",
    bedrockModelId: "anthropic.claude-opus-5-5",
    bedrockActions: ["bedrock:InvokeModel"],
    recallTarget: 0.9, faTarget: 0.15, maxAttempts: 3, alarmCooldownHours: 6,
    disagreementThreshold: 0.3, flagRateThreshold: 0.5, minJudged: 20, purge,
  });
  return Template.fromStack(stack);
}

test("routes: writes need IAM, reads and judging are public", () => {
  const t = template();
  for (const key of ["POST /prompts", "POST /prompts/{version}/promote", "POST /prompts/evaluate"]) {
    t.hasResourceProperties("AWS::ApiGatewayV2::Route", { RouteKey: key, AuthorizationType: "AWS_IAM" });
  }
  for (const key of ["POST /judge", "POST /decide", "GET /prompts", "GET /prompts/{version}"]) {
    t.hasResourceProperties("AWS::ApiGatewayV2::Route", { RouteKey: key, AuthorizationType: "NONE" });
  }
});

test("registry, live version, workflow, alarms, seed", () => {
  const t = template();
  t.hasResourceProperties("AWS::SageMaker::ModelPackageGroup", { ModelPackageGroupName: "cougle-translate-dev-decision-prompts" });
  t.hasResourceProperties("AWS::SSM::Parameter", { Name: "/cougle-translate/dev/decision/live-prompt-version", Value: "v2" });
  t.hasResourceProperties("AWS::StepFunctions::StateMachine", { StateMachineName: "cougle-translate-dev-revision" });
  t.resourceCountIs("AWS::CloudWatch::Alarm", 2);
  t.hasResourceProperties("AWS::Events::Rule", {
    EventPattern: Match.objectLike({ "detail-type": ["CloudWatch Alarm State Change"] }),
  });
  t.hasResourceProperties("AWS::Lambda::Function", {
    Handler: "decision_service.api.handler",
    Environment: { Variables: Match.objectLike({ ENDPOINT_NAME: "cougle-translate-dev-decider", LIVE_PARAM: names.livePromptParam }) },
  });
  t.hasResource("AWS::CloudFormation::CustomResource", Match.anyValue());
});

test("bucket and registry are retained unless purge", () => {
  const kept = template(false);
  kept.hasResource("AWS::S3::Bucket", { DeletionPolicy: "Retain" });
  kept.hasResource("AWS::SageMaker::ModelPackageGroup", { DeletionPolicy: "Retain" });
  const purged = template(true);
  purged.hasResource("AWS::S3::Bucket", { DeletionPolicy: "Delete" });
});

test("score step can run 15 minutes", () => {
  const t = template();
  t.hasResourceProperties("AWS::Lambda::Function", { Handler: "decision_service.revision.score_split", Timeout: 900 });
  assert.ok(true);
});
