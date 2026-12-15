import { test } from "node:test";
import assert from "node:assert/strict";
import * as fs from "node:fs";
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
    model: "StrandsAgents/strands-decider-E4B-gemma4-v2-2611",
    modelRevision: "main",
    modelDataUri: names.modelDataUri("111122223333", "main"),
    seedVersion: "v2",
    bedrockModelId: "mistral.mistral-large-3-675b-instruct",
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

function definition(t: Template): any {
  const sm = Object.values(t.findResources("AWS::StepFunctions::StateMachine"))[0] as any;
  const body = sm.Properties.DefinitionString;
  const text = typeof body === "string" ? body
    : body["Fn::Join"][1].map((part: unknown) => (typeof part === "string" ? part : "ARN")).join(body["Fn::Join"][0]);
  return JSON.parse(text);
}

test("timeouts: score step 15 minutes, rewrite 15 minutes, workflow 3 hours", () => {
  const t = template();
  t.hasResourceProperties("AWS::Lambda::Function", { Handler: "decision_service.revision.score_split", Timeout: 900 });
  t.hasResourceProperties("AWS::Lambda::Function", { Handler: "decision_service.revision.rewrite", Timeout: 900 });
  assert.equal(definition(t).TimeoutSeconds, 10800);
});

test("workflow: every task except Record catches into Record with $.error", () => {
  const states = definition(template()).States;
  for (const name of ["Start", "Record", "GoodEnoughOrOutOfAttempts", "CandidateValid"]) {
    assert.ok(states[name], `missing state ${name}`);
  }
  const tasks = Object.entries(states).filter(([n, s]: [string, any]) => s.Type === "Task" && n !== "Record");
  assert.ok(tasks.length >= 9);
  for (const [name, state] of tasks as [string, any][]) {
    assert.ok(state.Catch?.some((c: any) => c.Next === "Record" && c.ResultPath === "$.error"), `${name} has no Catch to Record`);
  }
});

test("runtime read timeout and retries: only the score step is slower and retries", () => {
  const t = template();
  const fns = Object.values(t.findResources("AWS::Lambda::Function")) as any[];
  for (const f of fns) {
    const vars = f.Properties.Environment?.Variables ?? {};
    const isScore = f.Properties.Handler === "decision_service.revision.score_split";
    assert.equal(vars.RUNTIME_READ_TIMEOUT, isScore ? "60" : undefined, f.Properties.Handler);
    assert.equal(vars.RUNTIME_MAX_ATTEMPTS, isScore ? "2" : undefined, f.Properties.Handler);
  }
});

test("model packages point at model-ref/ in the service bucket, not the endpoint bucket", () => {
  const t = template();
  t.hasResourceProperties("AWS::Lambda::Function", {
    Handler: "decision_service.revision.accept",
    Environment: { Variables: Match.objectLike({
      MODEL_DATA_URI: "s3://cougle-translate-dev-decision-111122223333/model-ref/strands-decider-E4B-gemma4-v2-2611/main/",
      DECIDER_MODEL_ID: "StrandsAgents/strands-decider-E4B-gemma4-v2-2611",
      DECIDER_MODEL_S3_URI: names.modelDataUri("111122223333", "main"),
    }) },
  });
});

test("rewrite function may invoke only the configured Bedrock model", () => {
  const t = template();
  const fns = t.findResources("AWS::Lambda::Function", { Properties: { Handler: "decision_service.revision.rewrite" } });
  const roleId = Object.values(fns)[0].Properties.Role["Fn::GetAtt"][0];
  t.hasResourceProperties("AWS::IAM::Policy", {
    Roles: [{ Ref: roleId }],
    PolicyDocument: { Statement: Match.arrayWith([Match.objectLike({
      Action: "bedrock:InvokeModel",
      Resource: "arn:aws:bedrock:us-east-1::foundation-model/mistral.mistral-large-3-675b-instruct",
    })]) },
  });
});

test("no policy grants a bedrock-mantle action", () => {
  assert.ok(!JSON.stringify(template().toJSON()).includes("bedrock-mantle"));
});

test("cdk.json grants bedrock:InvokeModel on Mistral Large 3", () => {
  const cdkJson = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "cdk.json"), "utf8"));
  assert.deepEqual(cdkJson.context.bedrock_actions, ["bedrock:InvokeModel"]);
  assert.equal(cdkJson.context.bedrock_model_id, "mistral.mistral-large-3-675b-instruct");
});
