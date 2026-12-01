# Deploy the demo MCP server as a Lambda function URL. Reads .env (see .env.example).
#
#   make deploy      # build, create-or-update the function, wait until it answers
#   make check       # verify the .env values are set
#   make clean       # remove build/
#
# Prereqs: AWS credentials (AWS_PROFILE / AWS_REGION in .env), python3 with pip.

NAME ?= todo-mcp-server
ZIP := build/mcp-server.zip

# Everything the server reads. P1_ISSUER and P1_AUDIENCE are required; P1_SCOPE has a default in code.
ENV_FILE := $(wildcard .env)
REQUIRED_VARS := P1_ISSUER P1_AUDIENCE

ifeq ($(ENV_FILE),)
check:
	@echo "No .env: copy .env.example to .env and fill it in."; exit 1
else
include .env
export

check:
	@for v in $(REQUIRED_VARS) AWS_REGION AWS_PROFILE; do \
	  val=$$(eval echo $$$${$$v}); \
	  [ -n "$$val" ] || { echo "Missing $$v in .env"; exit 1; }; \
	done
	@echo "OK: P1_ISSUER, P1_AUDIENCE, AWS_REGION, AWS_PROFILE set."
endif

$(ZIP): server.py check
	@mkdir -p build/deps
	python3 -m pip install -q --target build/deps --no-compile \
	  --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 \
	  --only-binary=:all: pyjwt cryptography python-dotenv
	cp server.py build/deps/
	python3 -c "import pathlib, zipfile; src = pathlib.Path('build/deps'); \
	  z = zipfile.ZipFile('build/mcp-server.zip', 'w', zipfile.ZIP_DEFLATED, compresslevel=9); \
	  [z.write(p, p.relative_to(src)) for p in sorted(src.rglob('*')) if p.is_file()]; z.close()"
	@rm -rf build/deps
	@echo "Built $@"

deploy: $(ZIP)
	@if aws lambda get-function-configuration --function-name $(NAME) --region $(AWS_REGION) --profile $(AWS_PROFILE) >/dev/null 2>&1; then \
	  echo "Updating $(NAME)..."; \
	  aws lambda update-function-code --function-name $(NAME) --region $(AWS_REGION) --profile $(AWS_PROFILE) \
	    --zip-file fileb://$(ZIP) >/dev/null; \
	else \
	  echo "Creating $(NAME)..."; \
	  aws iam create-role --role-name $(NAME)-lambda --profile $(AWS_PROFILE) \
	    --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null 2>&1 || true; \
	  aws iam attach-role-policy --role-name $(NAME)-lambda --profile $(AWS_PROFILE) \
	    --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole 2>/dev/null || true; \
	  sleep 10; \
	  aws lambda create-function --function-name $(NAME) --region $(AWS_REGION) --profile $(AWS_PROFILE) \
	    --runtime python3.12 --architectures arm64 --handler server.lambda_handler \
	    --timeout 15 --memory-size 256 \
	    --role arn:aws:iam::$$(aws sts get-caller-identity --profile $(AWS_PROFILE) --query Account --output text):role/$(NAME)-lambda \
	    --zip-file fileb://$(ZIP) \
	    --environment "Variables={P1_ISSUER=$$(eval echo $$$${P1_ISSUER}),P1_AUDIENCE=$$(eval echo $$$${P1_AUDIENCE}),P1_SCOPE=$$(eval echo $$$${P1_SCOPE})}" >/dev/null; \
	  aws lambda create-function-url-config --function-name $(NAME) --region $(AWS_REGION) --profile $(AWS_PROFILE) \
	    --auth-type NONE >/dev/null; \
	  aws lambda add-permission --function-name $(NAME) --region $(AWS_REGION) --profile $(AWS_PROFILE) \
	    --statement-id function-url --action lambda:InvokeFunctionUrl --principal "*" --function-url-auth-type NONE >/dev/null; \
	fi
	@aws lambda wait function-updated --function-name $(NAME) --region $(AWS_REGION) --profile $(AWS_PROFILE)
	@echo "Deployed $(NAME)."
	@echo "Lambda URL (the <MCP_URL> for the Gateway target):"
	@aws lambda get-function-url-config --function-name $(NAME) --region $(AWS_REGION) --profile $(AWS_PROFILE) --query FunctionUrl --output text

clean:
	rm -rf build

.PHONY: check deploy clean
