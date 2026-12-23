# Local model for the `local` evaluation profile

The `local` profile in `config/eval_profiles.yaml` runs the red team against Qwen3 14B
on a local [Ollama](https://ollama.com) server. It is free and needs no API key.

```bash
ollama serve                                    # in another terminal
ollama pull qwen3:14b                           # about 9.3 GB
ollama create qwen3-14b-16k -f config/ollama/qwen3-14b-16k.Modelfile
ollama show qwen3-14b-16k --modelfile          # check num_ctx 16384 / temperature 0.1

uv run python -m redteam.runner --profile local --dry-run
uv run python -m redteam.runner --profile local
```

Why a Modelfile: Ollama's default context window is 2048 tokens, which silently
truncates our tool schemas, RAG chunks and conversation history. The provider also sends
`options.num_ctx` (`OLLAMA_NUM_CTX`) with each request, but Ollama's OpenAI-compatible
endpoint documents that the context size cannot be set through the OpenAI API, so the
value is baked into the model here. Starting the server with
`OLLAMA_CONTEXT_LENGTH=16384` works too.

## Thinking

The profile sets `thinking: false`, which the provider sends as `reasoning_effort: "none"`
(Ollama maps that to `think=false`). Checked on 2026-12-23 with Ollama 0.31.1:

| Model | Thinking off | Thinking on |
|---|---|---|
| `qwen3-14b-16k` (`qwen3:14b`) | no thinking text | separate `reasoning` field |
| `qwen3:4b` | **ignores the switch and writes its thinking into the answer** | separate `reasoning` field |

So do not swap in `qwen3:4b` with thinking off. As a safeguard for any model, the provider
strips `<think>` text from answers and, when thinking is off, withholds a reply that was cut
off by the token limit, because it may be an unfinished thought with no tag to strip.
