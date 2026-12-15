/**
 * The decision service: HTTP API, Python Lambdas, prompt bucket, Model Registry group, live-version
 * parameter, loop 2 workflow, and the alarms that start it. About free while idle. The bucket and the
 * registry group are retained on destroy unless -c purge=true.
 */
import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import { CfnOutput, CustomResource, Duration, RemovalPolicy, Stack, StackProps } from "aws-cdk-lib";
import * as apigw from "aws-cdk-lib/aws-apigatewayv2";
import { HttpIamAuthorizer } from "aws-cdk-lib/aws-apigatewayv2-authorizers";
import { HttpLambdaIntegration } from "aws-cdk-lib/aws-apigatewayv2-integrations";
import * as cw from "aws-cdk-lib/aws-cloudwatch";
import * as events from "aws-cdk-lib/aws-events";
import * as targets from "aws-cdk-lib/aws-events-targets";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as sagemaker from "aws-cdk-lib/aws-sagemaker";
import * as ssm from "aws-cdk-lib/aws-ssm";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct } from "constructs";
import { Names } from "./naming";
import { pythonCode } from "./python-code";
import { RevisionWorkflow } from "./revision-workflow";

const NAMESPACE = "COUGleTranslate/Decision";

export interface DecisionServiceStackProps extends StackProps {
  readonly names: Names;
  readonly repoRoot: string;
  readonly imageUri: string;
  /** Hugging Face model id of the Strands Decider, e.g. StrandsAgents/strands-decider-E4B-gemma4-v2-2611. */
  readonly model: string;
  readonly modelRevision: string;
  /** Where the endpoint stack copies the model (its own bucket). Recorded on each model package. */
  readonly modelDataUri: string;
  readonly seedVersion: string;
  readonly bedrockModelId: string;
  readonly bedrockActions: string[];
  readonly recallTarget: number;
  readonly faTarget: number;
  readonly maxAttempts: number;
  readonly alarmCooldownHours: number;
  readonly disagreementThreshold: number;
  readonly flagRateThreshold: number;
  readonly minJudged: number;
  readonly purge: boolean;
}

export class DecisionServiceStack extends Stack {
  constructor(scope: Construct, id: string, props: DecisionServiceStackProps) {
    super(scope, id, props);
    const n = props.names;
    const keep = props.purge ? RemovalPolicy.DESTROY : RemovalPolicy.RETAIN;
    const arn = (service: string, resource: string) =>
      `arn:${this.partition}:${service}:${this.region}:${this.account}:${resource}`;
    const endpointArn = arn("sagemaker", `endpoint/${n.endpointName}`);
    const stateMachineArn = arn("states", `stateMachine:${n.stateMachineName}`);

    const bucket = new s3.Bucket(this, "Data", {
      bucketName: n.serviceBucketName(this.account),
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: false,
      removalPolicy: keep,
      autoDeleteObjects: props.purge,
    });
    const liveParam = new ssm.StringParameter(this, "LivePromptVersion", {
      parameterName: n.livePromptParam,
      description: "Prompt version the decision service uses; changed by POST /prompts/{version}/promote",
      stringValue: props.seedVersion,
    });
    const group = new sagemaker.CfnModelPackageGroup(this, "PromptRegistry", {
      modelPackageGroupName: n.groupName,
      modelPackageGroupDescription: "COUGle Translate decision model prompt versions",
    });
    group.applyRemovalPolicy(keep);

    // Model packages reference a stable marker prefix in this (retained) bucket, so the registry never
    // depends on the endpoint stack's bucket existing (spec risk 2 fallback). The real weights' URI
    // is recorded as metadata on each package.
    const modelShortName = props.model.split("/").pop();
    const modelRefUri = `s3://${n.serviceBucketName(this.account)}/model-ref/${modelShortName}/${props.modelRevision}/`;

    const code = pythonCode(props.repoRoot);
    const environment = {
      BUCKET: bucket.bucketName,
      ENDPOINT_NAME: n.endpointName,
      LIVE_PARAM: n.livePromptParam,
      GROUP_NAME: n.groupName,
      IMAGE_URI: props.imageUri,
      MODEL_DATA_URI: modelRefUri,
      DECIDER_MODEL_ID: props.model,
      DECIDER_MODEL_S3_URI: props.modelDataUri,
      STATE_MACHINE_ARN: stateMachineArn,
      BEDROCK_MODEL_ID: props.bedrockModelId,
      RECALL_TARGET: String(props.recallTarget),
      FA_TARGET: String(props.faTarget),
      MAX_ATTEMPTS: String(props.maxAttempts),
      ALARM_COOLDOWN_HOURS: String(props.alarmCooldownHours),
    };
    const fn = (id: string, handler: string, timeout: Duration, memorySize = 512) => {
      const logGroup = new logs.LogGroup(this, `${id}Logs`, {
        retention: logs.RetentionDays.TWO_WEEKS, removalPolicy: RemovalPolicy.DESTROY,
      });
      const f = new lambda.Function(this, id, {
        runtime: lambda.Runtime.PYTHON_3_12, architecture: lambda.Architecture.X86_64,
        code, handler, timeout, memorySize, environment, logGroup,
      });
      bucket.grantReadWrite(f);
      return f;
    };

    const api = fn("Api", "decision_service.api.handler", Duration.seconds(29));
    const start = fn("RevisionStart", "decision_service.revision.start", Duration.minutes(1));
    const scoreSplit = fn("RevisionScoreSplit", "decision_service.revision.score_split", Duration.minutes(15));
    scoreSplit.addEnvironment("RUNTIME_READ_TIMEOUT", "60");  // the API keeps the 10 s default
    scoreSplit.addEnvironment("RUNTIME_MAX_ATTEMPTS", "2");   // the API keeps no retries
    const evaluateLive = fn("RevisionEvaluateLive", "decision_service.revision.evaluate_live", Duration.minutes(5));
    const rewrite = fn("RevisionRewrite", "decision_service.revision.rewrite", Duration.minutes(15));
    const evaluateCandidate = fn("RevisionEvaluateCandidate", "decision_service.revision.evaluate_candidate", Duration.minutes(5));
    const accept = fn("RevisionAccept", "decision_service.revision.accept", Duration.minutes(5));
    const record = fn("RevisionRecord", "decision_service.revision.record", Duration.minutes(1));
    const seed = fn("Seed", "decision_service.seed.on_event", Duration.minutes(2));

    // ---- permissions -------------------------------------------------------------------
    const registryStatement = () => new iam.PolicyStatement({
      actions: ["sagemaker:CreateModelPackage", "sagemaker:DescribeModelPackage", "sagemaker:UpdateModelPackage",
        "sagemaker:ListModelPackages"],
      resources: [arn("sagemaker", `model-package-group/${n.groupName}`), arn("sagemaker", `model-package/${n.groupName}/*`)],
    });
    const listPackages = () => new iam.PolicyStatement({ actions: ["sagemaker:ListModelPackages"], resources: ["*"] });
    for (const f of [api, start, accept, seed]) {
      f.addToRolePolicy(registryStatement());
      f.addToRolePolicy(listPackages());
      liveParam.grantRead(f);
    }
    liveParam.grantWrite(api);
    for (const f of [api, scoreSplit]) {
      f.addToRolePolicy(new iam.PolicyStatement({ actions: ["sagemaker:InvokeEndpoint"], resources: [endpointArn] }));
    }
    start.addToRolePolicy(new iam.PolicyStatement({ actions: ["sagemaker:DescribeEndpoint"], resources: [endpointArn] }));
    start.addToRolePolicy(new iam.PolicyStatement({ actions: ["states:ListExecutions"], resources: [stateMachineArn] }));
    api.addToRolePolicy(new iam.PolicyStatement({ actions: ["states:StartExecution"], resources: [stateMachineArn] }));
    rewrite.addToRolePolicy(new iam.PolicyStatement({
      actions: props.bedrockActions,
      resources: bedrockModelArns(this.region, this.account, props.bedrockModelId),
    }));

    // ---- seed prompt version -----------------------------------------------------------
    const seedFile = path.join(props.repoRoot, "models", "decision", "prompts", `${props.seedVersion}.json`);
    const seedHash = crypto.createHash("sha256").update(fs.readFileSync(seedFile)).digest("hex").slice(0, 16);
    const provider = new cr.Provider(this, "SeedProvider", { onEventHandler: seed });
    const seedResource = new CustomResource(this, "SeedPrompt", {
      serviceToken: provider.serviceToken,
      properties: { SeedVersion: props.seedVersion, PromptHash: seedHash },
    });
    seedResource.node.addDependency(group, liveParam, bucket);

    // ---- loop 2 ------------------------------------------------------------------------
    const workflow = new RevisionWorkflow(this, "Revision", {
      functions: { start, scoreSplit, evaluateLive, rewrite, evaluateCandidate, accept, record },
      stateMachineName: n.stateMachineName,
      maxAttempts: props.maxAttempts,
    });

    // ---- HTTP API ----------------------------------------------------------------------
    const httpApi = new apigw.HttpApi(this, "HttpApi", {
      apiName: `${n.prefix}-decision-api`,
      corsPreflight: {
        allowOrigins: ["*"],
        allowMethods: [apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.POST, apigw.CorsHttpMethod.OPTIONS],
        allowHeaders: ["content-type", "authorization", "x-amz-date", "x-amz-security-token"],
        maxAge: Duration.minutes(5),
      },
    });
    const stage = httpApi.defaultStage?.node.defaultChild as apigw.CfnStage;
    stage.defaultRouteSettings = { throttlingBurstLimit: 10, throttlingRateLimit: 5 };
    const integration = new HttpLambdaIntegration("ApiIntegration", api);
    const iamAuth = new HttpIamAuthorizer();
    const route = (p: string, method: apigw.HttpMethod, authorizer?: HttpIamAuthorizer) =>
      httpApi.addRoutes({ path: p, methods: [method], integration, authorizer });
    route("/judge", apigw.HttpMethod.POST);
    route("/decide", apigw.HttpMethod.POST);
    route("/prompts", apigw.HttpMethod.GET);
    route("/prompts/{version}", apigw.HttpMethod.GET);
    route("/prompts", apigw.HttpMethod.POST, iamAuth);
    route("/prompts/{version}/promote", apigw.HttpMethod.POST, iamAuth);
    route("/prompts/evaluate", apigw.HttpMethod.POST, iamAuth);

    // ---- alarms that start loop 2 ------------------------------------------------------
    const metric = (name: string, statistic: string) =>
      new cw.Metric({ namespace: NAMESPACE, metricName: name, statistic, period: Duration.hours(1) });
    const guardedAlarm = (id: string, alarmName: string, metricName: string, threshold: number, description: string) =>
      new cw.Alarm(this, id, {
        alarmName,
        alarmDescription: description,
        metric: new cw.MathExpression({
          expression: `IF(n >= ${props.minJudged}, v, 0)`,
          usingMetrics: { v: metric(metricName, "Average"), n: metric("Judged", "SampleCount") },
          period: Duration.hours(1),
        }),
        threshold,
        evaluationPeriods: 1,
        comparisonOperator: cw.ComparisonOperator.GREATER_THAN_THRESHOLD,
        treatMissingData: cw.TreatMissingData.NOT_BREACHING,
      });
    const disagreement = guardedAlarm("RuleDisagreementAlarm", `${n.prefix}-decision-rule-disagreement`,
      "RuleDisagreement", props.disagreementThreshold, "Decision model often disagrees with the rule checks");
    const flagRate = guardedAlarm("FlagRateAlarm", `${n.prefix}-decision-flag-rate`,
      "Flagged", props.flagRateThreshold, "Decision model flags an unusual share of sentences");
    new events.Rule(this, "AlarmStartsRevision", {
      eventPattern: {
        source: ["aws.cloudwatch"],
        detailType: ["CloudWatch Alarm State Change"],
        resources: [disagreement.alarmArn, flagRate.alarmArn],
        detail: { state: { value: ["ALARM"] } },
      },
      targets: [new targets.SfnStateMachine(workflow.stateMachine, {
        input: events.RuleTargetInput.fromObject({ trigger: "alarm" }),
      })],
    });

    new CfnOutput(this, "ApiUrl", { value: httpApi.apiEndpoint });
    new CfnOutput(this, "BucketName", { value: bucket.bucketName });
    new CfnOutput(this, "StateMachineArn", { value: workflow.stateMachine.stateMachineArn });
    new CfnOutput(this, "LivePromptParam", { value: n.livePromptParam });
    new CfnOutput(this, "ModelPackageGroup", { value: n.groupName });
  }
}

/** ARNs that bedrock:InvokeModel (and so Converse) needs for a model id. A cross-region inference
 * profile id such as `us.anthropic.claude-haiku-4-5-20251001-v1:0` needs the profile and the base
 * model in every region the profile routes to; an in-region id needs only its foundation model. */
export function bedrockModelArns(region: string, account: string, modelId: string): string[] {
  const profile = /^(us|eu|apac|global)\.(.+)$/.exec(modelId);
  if (!profile) return [`arn:aws:bedrock:${region}::foundation-model/${modelId}`];
  return [
    `arn:aws:bedrock:${region}:${account}:inference-profile/${modelId}`,
    `arn:aws:bedrock:*::foundation-model/${profile[2]}`,
  ];
}
