# Google ADK agents

`prebill_agent.py`, `collections_agent.py`, `root_agent.py` (routes to the two specialists), `agent_config.py` (model + MCP toolset config, safety instructions), `session_manager.py`.

- Tools come from the MCP server (`mcp/server.py`) over stdio via ADK `McpToolset`; verified to list tools without a model.
- Model: Azure AI Foundry through ADK `LiteLlm("azure/<deployment>")`, configured by `AZURE_AI_FOUNDRY_*`. If unset, a placeholder model name is used and agents can be imported but **not run**.
- Instructions forbid approving/releasing/sending and inventing data; agents can only draft and recommend.
- Real model runs are untested in this repo (no credentials were available).

```powershell
pip install -r requirements-ai.txt
python -c "from agents.adk.root_agent import build_root_agent; print(build_root_agent().name)"
```
