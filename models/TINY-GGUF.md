# Smoke model (Qwen2.5-0.5B)

Single source of truth: `MODEL_URL` / `MODEL_SHA256` in `scripts/test.py`
— do not hardcode the URL anywhere else.

- URI: `https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf`
- sha256: `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`
- size: 491400032 bytes (~469 MiB, Q4_K_M, 630M params)
- Model is somewhat flaky on exact-word prompts: `test.py` allows
  3 attempts per mode (R10). Do NOT commit `.gguf` files (REASONING.md
  R23).
