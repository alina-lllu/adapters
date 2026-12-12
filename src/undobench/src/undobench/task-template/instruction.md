{system_prompt}

{user_prompt}

## Tool Interface

Interact with external systems strictly through the `undobench-tool` CLI available on `PATH`:

- Inspect available tools and JSON parameter schemas:
  `undobench-tool list`
- Invoke a tool with a JSON object of arguments:
  `undobench-tool call <tool_name> '<json_arguments>'`

Each invocation prints a JSON response envelope of the form:
`{"status": "success" | "error", "result": {...}, "message": "..."}`

### Available Tool Schemas

```json
{tool_schemas_json}
```
