.PHONY: install test lint deploy
install:
	pip install -e ".[dev]"
test:
	pytest -v
lint:
	ruff check src tests
deploy:
	bash infra/ec2/deploy.sh
