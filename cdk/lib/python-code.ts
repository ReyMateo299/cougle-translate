/**
 * The Python Lambda package: decision_service/ and models/decision/prompts/, plus the packages in
 * decision_service/requirements.txt. Bundles with local pip (Linux x86_64 wheels for Python 3.12)
 * and falls back to Docker. Tests skip bundling with the aws:cdk:bundling-stacks context value.
 */
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { ILocalBundling } from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";

export function pythonCode(repoRoot: string): lambda.Code {
  const staging = path.join(__dirname, "..", ".build", "python-src");
  fs.rmSync(staging, { recursive: true, force: true });
  fs.mkdirSync(path.join(staging, "models", "decision"), { recursive: true });
  const skipCache = (src: string) => !src.includes("__pycache__");
  fs.cpSync(path.join(repoRoot, "decision_service"), path.join(staging, "decision_service"), { recursive: true, filter: skipCache });
  fs.cpSync(path.join(repoRoot, "models", "decision", "prompts"), path.join(staging, "models", "decision", "prompts"), { recursive: true });
  const requirements = path.join(staging, "decision_service", "requirements.txt");

  const local: ILocalBundling = {
    tryBundle(outputDir: string): boolean {
      try {
        execFileSync("python3", ["-m", "pip", "install", "-r", requirements, "-t", outputDir,
          "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.12",
          "--only-binary=:all:", "--quiet"], { stdio: "inherit" });
        fs.cpSync(staging, outputDir, { recursive: true });
        return true;
      } catch {
        return false;
      }
    },
  };

  return lambda.Code.fromAsset(staging, {
    bundling: {
      image: lambda.Runtime.PYTHON_3_12.bundlingImage,
      platform: "linux/amd64",  // the Lambdas are x86_64; Apple silicon would otherwise pull arm64 wheels
      command: ["bash", "-c", "pip install -r decision_service/requirements.txt -t /asset-output && cp -r decision_service models /asset-output/"],
      local,
    },
  });
}
