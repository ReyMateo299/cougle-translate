/** Every resource name, from the project and environment context values (no literals elsewhere). */

/** Deep Learning Containers registry account per region (strands-decider deploy/sagemaker). */
const DLC_ACCOUNTS: Record<string, string> = {
  "us-east-1": "763104351884",
  "us-east-2": "763104351884",
  "us-west-1": "763104351884",
  "us-west-2": "763104351884",
};

export interface Names {
  project: string;
  environment: string;
  prefix: string;
  endpointName: string;
  endpointStackName: string;
  serviceStackName: string;
  groupName: string;
  livePromptParam: string;
  stateMachineName: string;
  modelBucketName(account: string): string;
  serviceBucketName(account: string): string;
  modelDataUri(account: string, revision: string): string;
}

export function namesFor(project: string, environment: string): Names {
  const prefix = `${project}-${environment}`;
  const endpointName = `${prefix}-decider`;
  const modelBucketName = (account: string) => `${prefix}-decider-models-${account}`;
  return {
    project,
    environment,
    prefix,
    endpointName,
    endpointStackName: `${prefix}-decider-endpoint`,
    serviceStackName: `${prefix}-decision-service`,
    groupName: `${prefix}-decision-prompts`,
    livePromptParam: `/${project}/${environment}/decision/live-prompt-version`,
    stateMachineName: `${prefix}-revision`,
    modelBucketName,
    serviceBucketName: (account: string) => `${prefix}-decision-${account}`,
    modelDataUri: (account: string, revision: string) =>
      `s3://${modelBucketName(account)}/${endpointName}/${revision}/`,
  };
}

export function dlcImageUri(region: string, tag: string): string {
  const account = DLC_ACCOUNTS[region];
  if (!account) throw new Error(`${region}: no strands-decider Deep Learning Container registry listed`);
  return `${account}.dkr.ecr.${region}.amazonaws.com/strands-decider:${tag}`;
}
