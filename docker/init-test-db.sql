-- Runs once, when the Docker volume is first created.
-- A separate, disposable database for the integration test suite.
CREATE DATABASE alphalens_test OWNER alphalens;
