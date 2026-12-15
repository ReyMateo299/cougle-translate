/** Loop 2 as a Step Functions state machine. Mirrors _run_until_decision in tests/test_ds_revision.py. */
import { Duration } from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as sfn from "aws-cdk-lib/aws-stepfunctions";
import * as tasks from "aws-cdk-lib/aws-stepfunctions-tasks";
import { Construct } from "constructs";

export interface RevisionFunctions {
  start: lambda.IFunction;
  scoreSplit: lambda.IFunction;
  evaluateLive: lambda.IFunction;
  rewrite: lambda.IFunction;
  evaluateCandidate: lambda.IFunction;
  accept: lambda.IFunction;
  record: lambda.IFunction;
}

export interface RevisionWorkflowProps {
  functions: RevisionFunctions;
  stateMachineName: string;
  maxAttempts: number;
}

export class RevisionWorkflow extends Construct {
  readonly stateMachine: sfn.StateMachine;

  constructor(scope: Construct, id: string, props: RevisionWorkflowProps) {
    super(scope, id);
    const f = props.functions;
    const withState = (extra: Record<string, unknown> = {}) =>
      sfn.TaskInput.fromObject({ state: sfn.JsonPath.entirePayload, ...extra });
    const invoke = (name: string, fn: lambda.IFunction, payload = withState()) =>
      new tasks.LambdaInvoke(this, name, { lambdaFunction: fn, payload, payloadResponseOnly: true });
    const score = (name: string, which: string, split: string) => invoke(name, f.scoreSplit, withState({ which, split }));

    const record = invoke("Record", f.record);
    const start = new tasks.LambdaInvoke(this, "Start", { lambdaFunction: f.start, payloadResponseOnly: true });
    const scoreLiveDev = score("ScoreLiveDev", "live", "dev");
    const evaluateLive = invoke("EvaluateLive", f.evaluateLive);
    const rewrite = invoke("Rewrite", f.rewrite);
    const scoreCandidateDev = score("ScoreCandidateDev", "candidate", "dev");
    const evaluateCandidate = invoke("EvaluateCandidate", f.evaluateCandidate);
    const scoreLiveTest = score("ScoreLiveTest", "live", "test");
    const scoreBestTest = score("ScoreBestTest", "best", "test");
    const accept = invoke("Accept", f.accept);

    for (const t of [start, scoreLiveDev, evaluateLive, rewrite, scoreCandidateDev, evaluateCandidate,
      scoreLiveTest, scoreBestTest, accept]) {
      t.addCatch(record, { resultPath: "$.error" });
    }

    const testAndAccept = scoreLiveTest.next(scoreBestTest).next(accept).next(record);
    const enough = new sfn.Choice(this, "GoodEnoughOrOutOfAttempts")
      .when(sfn.Condition.or(
        sfn.Condition.booleanEquals("$.meets", true),
        sfn.Condition.numberGreaterThanEquals("$.attempt", props.maxAttempts),
      ), testAndAccept)
      .otherwise(rewrite);
    const candidateValid = new sfn.Choice(this, "CandidateValid")
      .when(sfn.Condition.isPresent("$.candidate.key"), scoreCandidateDev.next(evaluateCandidate).next(enough))
      .otherwise(enough);
    rewrite.next(candidateValid);
    const healthy = new sfn.Choice(this, "Healthy")
      .when(sfn.Condition.booleanEquals("$.healthy", true), record)
      .otherwise(enough);
    const skip = new sfn.Choice(this, "Skip")
      .when(sfn.Condition.isNotNull("$.skip"), record)
      .otherwise(scoreLiveDev.next(evaluateLive).next(healthy));

    this.stateMachine = new sfn.StateMachine(this, "StateMachine", {
      stateMachineName: props.stateMachineName,
      definitionBody: sfn.DefinitionBody.fromChainable(start.next(skip)),
      timeout: Duration.hours(2),
    });
  }
}
