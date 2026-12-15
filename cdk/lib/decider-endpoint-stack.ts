/**
 * Strands Decider on a SageMaker real-time endpoint. Adapted from strands-decider
 * deploy/sagemaker/lib/decider-endpoint-stack.ts (Apache-2.0, see vendor/strands-decider-common/NOTICE.md),
 * reduced to the published GPU Deep Learning Container. About $1/hour while it exists: destroy it
 * after every session (cdk destroy <prefix>-decider-endpoint).
 */
import { CfnOutput, RemovalPolicy, Stack, StackProps } from "aws-cdk-lib";
import * as codebuild from "aws-cdk-lib/aws-codebuild";
import * as iam from "aws-cdk-lib/aws-iam";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as sagemaker from "aws-cdk-lib/aws-sagemaker";
import { NodejsBuild } from "@cdklabs/deploy-time-build";
import { Construct } from "constructs";
import { fetchModelBuild } from "../vendor/strands-decider-common/fetch-model-build";
import { Names } from "./naming";

const DLC_INSTANCE = /^ml\.(g5|g6|g6e|p4d|p4de|p5|p5e|p5en)\.[a-z0-9]+$/;
const GPU_AMI_VERSION = "al2023-ami-sagemaker-inference-gpu-4-1";

export interface DeciderEndpointStackProps extends StackProps {
  readonly names: Names;
  readonly model: string;
  readonly modelRevision: string;
  readonly instanceType: string;
  readonly imageUri: string;
}

export class DeciderEndpointStack extends Stack {
  constructor(scope: Construct, id: string, props: DeciderEndpointStackProps) {
    super(scope, id, props);
    const { names, model, modelRevision, instanceType, imageUri } = props;
    if (!DLC_INSTANCE.test(instanceType)) {
      throw new Error(`${instanceType}: the strands-decider DLC runs on ml.g5, ml.g6, ml.g6e, ml.p4d(e), ml.p5(e/en)`);
    }

    // The model, copied from the Hugging Face Hub into this bucket by a CodeBuild job during deploy.
    const bucket = new s3.Bucket(this, "Models", {
      bucketName: names.modelBucketName(this.account),
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });
    const prefix = `${names.endpointName}/${modelRevision}/`;
    const modelData = new NodejsBuild(this, "ModelData", {
      ...fetchModelBuild(model, modelRevision),
      computeType: codebuild.ComputeType.LARGE,
      destinationBucket: bucket,
      destinationKeyPrefix: prefix,
    });

    const role = new iam.Role(this, "ExecutionRole", { assumedBy: new iam.ServicePrincipal("sagemaker.amazonaws.com") });
    role.addToPolicy(new iam.PolicyStatement({
      actions: ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
      resources: [`arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/sagemaker/*`],
    }));
    role.addToPolicy(new iam.PolicyStatement({ actions: ["cloudwatch:PutMetricData"], resources: ["*"] }));
    const [registryAccount] = imageUri.split(".");
    role.addToPolicy(new iam.PolicyStatement({
      actions: ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"],
      resources: [`arn:${this.partition}:ecr:${this.region}:${registryAccount}:repository/strands-decider`],
    }));
    role.addToPolicy(new iam.PolicyStatement({ actions: ["ecr:GetAuthorizationToken"], resources: ["*"] }));
    bucket.grantRead(role);

    const cfnModel = new sagemaker.CfnModel(this, "Model", {
      executionRoleArn: role.roleArn,
      primaryContainer: {
        image: imageUri,
        modelDataSource: {
          s3DataSource: { s3Uri: bucket.s3UrlForObject(prefix), s3DataType: "S3Prefix", compressionType: "None" },
        },
        environment: {
          DECIDER_CHECKPOINT: `/opt/ml/model/${model.split("/").pop()}`,
          DECIDER_DEVICE: "cuda",
          DECIDER_MAX_CONCURRENCY: "1",
          DECIDER_ARGS: "",
        },
      },
    });
    cfnModel.node.addDependency(role, modelData);

    const config = new sagemaker.CfnEndpointConfig(this, "EndpointConfig", {
      productionVariants: [{
        variantName: "AllTraffic",
        modelName: cfnModel.attrModelName,
        instanceType,
        initialInstanceCount: 1,
        initialVariantWeight: 1,
        inferenceAmiVersion: GPU_AMI_VERSION,
        modelDataDownloadTimeoutInSeconds: 3600,
        containerStartupHealthCheckTimeoutInSeconds: 1800,
      }],
    });

    const endpoint = new sagemaker.CfnEndpoint(this, "Endpoint", {
      endpointName: names.endpointName,
      endpointConfigName: config.attrEndpointConfigName,
    });

    new CfnOutput(this, "EndpointName", { value: endpoint.attrEndpointName });
    new CfnOutput(this, "ModelDataS3Uri", { value: bucket.s3UrlForObject(prefix) });
  }
}
