import { test } from "node:test";
import assert from "node:assert/strict";
import { App } from "aws-cdk-lib";
import { Template } from "aws-cdk-lib/assertions";
import { DeciderEndpointStack } from "../lib/decider-endpoint-stack";
import { dlcImageUri, namesFor } from "../lib/naming";

const env = { account: "111122223333", region: "us-east-1" };
const names = namesFor("cougle-translate", "dev");
const props = {
  env, names, model: "StrandsAgents/strands-decider-E4B-gemma4-v2-2611", modelRevision: "main",
  instanceType: "ml.g6.xlarge", imageUri: dlcImageUri("us-east-1", "serve-sagemaker-cuda-v1"),
};

test("endpoint stack: named endpoint on the GPU instance with the DLC image", () => {
  const t = Template.fromStack(new DeciderEndpointStack(new App(), "E", props));
  t.hasResourceProperties("AWS::SageMaker::Endpoint", { EndpointName: "cougle-translate-dev-decider" });
  t.hasResourceProperties("AWS::SageMaker::EndpointConfig", {
    ProductionVariants: [{ InstanceType: "ml.g6.xlarge", InitialInstanceCount: 1,
      InferenceAmiVersion: "al2023-ami-sagemaker-inference-gpu-4-1" }],
  });
  t.hasResourceProperties("AWS::SageMaker::Model", {
    PrimaryContainer: {
      Image: props.imageUri,
      Environment: { DECIDER_CHECKPOINT: "/opt/ml/model/strands-decider-E4B-gemma4-v2-2611", DECIDER_DEVICE: "cuda" },
    },
  });
  t.hasResourceProperties("AWS::S3::Bucket", { BucketName: "cougle-translate-dev-decider-models-111122223333" });
});

test("endpoint stack: refuses instances the DLC does not run on", () => {
  assert.throws(() => new DeciderEndpointStack(new App(), "E", { ...props, instanceType: "ml.m5.xlarge" }), /DLC/);
});
