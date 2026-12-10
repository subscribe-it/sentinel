from pydantic_settings import BaseSettings


class RuntimeSettings(BaseSettings):
    agent_spec: str = "/agent/agent.yaml"
    litellm_url: str = "http://litellm:4000"
    litellm_key: str = ""  # virtual key per agent (budget enforced by LiteLLM)
    mcp_url: str = "http://agentgateway:3000/mcp"
    mcp_token: str = ""  # Keycloak client-credentials token (refresh handled by sidecar/TODO)
    host: str = "0.0.0.0"  # noqa: S104  # nosec B104 - container network only
    port: int = 8200
    public_url: str = ""  # URL other agents use to reach this one (Agent Card)
