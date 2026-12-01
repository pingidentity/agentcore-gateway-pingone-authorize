.PHONY: build test package clean docker-build docker-package

build:
	cargo lambda build --release --arm64 --bin bedrock

test:
	cargo test

package: build
	cd target/lambda/bedrock && zip -q bootstrap.zip bootstrap

clean:
	cargo clean

docker-build:
	mkdir -p target-lambda
	docker run --rm --platform linux/arm64 -v "$(CURDIR)":/src -w /src \
		-v acgw-cargo-registry:/root/.cargo/registry -v acgw-cargo-target:/target \
		public.ecr.aws/amazonlinux/amazonlinux:2023 bash -c '\
		dnf install -y -q gcc >/dev/null && \
		curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal && \
		. $$HOME/.cargo/env && CARGO_TARGET_DIR=/target CARGO_PROFILE_RELEASE_STRIP=symbols cargo build --release --bin bedrock && \
		cp /target/release/bedrock /src/target-lambda/bootstrap'
	mkdir -p target/lambda/bedrock
	cp target-lambda/bootstrap target/lambda/bedrock/bootstrap

docker-package: docker-build
	cd target/lambda/bedrock && rm -f bootstrap.zip && zip -q bootstrap.zip bootstrap
