-- One schema + one role per service. Passwords come from Docker secrets in production.
CREATE SCHEMA IF NOT EXISTS api;
CREATE SCHEMA IF NOT EXISTS worker;
-- LiteLLM keeps virtual keys and spend in its own database.
CREATE DATABASE litellm;
