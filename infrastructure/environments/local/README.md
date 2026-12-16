# What `make local-validate` is doing

`make local-validate` runs the Terraform against LocalStack, a local AWS
emulator, before anything is spent on real AWS. This explains what it verifies
and how to read its output.

## The command sequence

```bash
docker compose up -d --wait
terraform -chdir=infrastructure/environments/local init
terraform -chdir=infrastructure/environments/local apply -auto-approve

awslocal sts get-caller-identity
awslocal s3 ls s3://cougle-translate-local-data-000000000000/ --recursive
```

Everything is written to `docs/localstack-validation.txt`.

## 1. Start LocalStack

`docker compose up -d --wait` starts the containers in `docker-compose.yml`
(here, just LocalStack), detached (`-d`), and blocks until the healthcheck
passes (`--wait`). Without `--wait`, Terraform would race the container and
fail with a connection refused.

LocalStack is an AWS emulator listening on `localhost:4566`. It answers the
same API calls as AWS for the services you enable (`SERVICES=s3,sts`
in the compose file). It does not emulate SageMaker in the free edition, so this
environment runs only the `storage` module.

## 2. Apply the Terraform

`environments/local` calls the same `storage` module as
`environments/dev`. The only differences are in `versions.tf`:

- `endpoints { ... = "http://localhost:4566" }` routes every API call to
  LocalStack instead of AWS.
- `access_key = "test"` / `secret_key = "test"`: LocalStack accepts any
  credentials. Setting fake ones keeps the provider from reading your real
  `~/.aws` profile, so you cannot accidentally create resources in AWS.
- `skip_*` flags turn off the provider's start-up checks that only make sense
  against real AWS.
- `environment = "local"` so every resource name reads `cougle-translate-local-*`
  and can never collide with `cougle-translate-dev-*`.

If `apply` fails here, your module code is wrong, not the emulator. Fix it
before you spend money running it against AWS.

## 3. `awslocal`

`awslocal` is the AWS CLI with the endpoint pre-set to `localhost:4566`.
`awslocal s3 ls` is exactly `aws --endpoint-url=http://localhost:4566 s3 ls`.
Everything you know about the AWS CLI applies.

### `sts get-caller-identity`

"Who am I?" Against AWS this returns your account and IAM principal. Against
LocalStack it always returns account `000000000000`:

```json
{
    "UserId": "AKIAIOSFODNN7EXAMPLE",
    "Account": "000000000000",
    "Arn": "arn:aws:iam::000000000000:root"
}
```

That account ID is why the bucket is `cougle-translate-local-data-000000000000`. The
storage module builds the name as
`${project}-${environment}-data-${account_id}`; in `dev` the suffix is your
real 12-digit account.

### `s3 ls ... --recursive`

Lists every object in the bucket. Expected:

```
2026-09-13 19:26:10          0 artifacts/
2026-09-13 19:26:10          0 features/
2026-09-13 19:26:10          0 processed/
2026-09-13 19:26:10          0 raw/
```

Four zero-byte objects whose keys end in `/`. S3 has no directories; an empty
object with a trailing slash is how a prefix is made to exist before anything
is written under it. Those are your four `aws_s3_object` resources.

## What passing proves, and what it does not

Passing proves your `storage` module produces the right
resources with the right names, and that your Terraform is syntactically and
semantically sound. That is worth knowing before an `apply` against AWS that
costs money and takes ten minutes to destroy.

It does not prove that any IAM policy grants the right permissions (LocalStack
Community does not enforce IAM), that the live API, Glue or monitoring modules
work (not run here), or that the resources behave under load. Check those
against real AWS.

## Teardown

```bash
make local-destroy   # terraform destroy in environments/local
make local-clean     # also stop the container and remove local state
```
