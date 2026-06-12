# WriteLLM

Windows AI overlay assistant that captures the focused window, asks Claude for a single-shot response, and pastes the result back into the original app.

## Run

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
setx ANTHROPIC_API_KEY "sk-ant-..."
python main.py
```

## Notes

- Designed for Windows 10/11.
- Press `Ctrl+Shift+Space` to open the prompt bar.
- `config.toml` is created automatically on first launch if it does not exist.
- If `Ctrl+V` does not work in your target app, set `paste_method = "wm_paste"` in `config.toml`.
- Set `provider = "anthropic"` to use Claude, or `provider = "ollama"` to use a local/self-hosted Ollama model.
- For Ollama, set `ollama_model` and `ollama_base_url` in `config.toml`.
- If your Ollama model does not support images, the app will retry the request without the screenshot attachment.
- When `provider = "anthropic"`, set `ANTHROPIC_API_KEY` or add `api_key` to `config.toml`.
- Set `log_model_payload = true` in `config.toml` to log a safe payload preview (first 200 chars of system/user text and whether an image is attached).
- When `log_model_payload = true`, full prompts are appended to `prompt_log_file` (default: `model_prompts.log`) with timestamp and request metadata.

