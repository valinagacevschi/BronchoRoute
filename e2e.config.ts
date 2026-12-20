import type { E2EConfig } from 'e2e';
import { web } from '@e2e-dev/web';
import { electron } from '@e2e-dev/electron';
import { createOpenAICompatible } from '@ai-sdk/openai-compatible';

export default {
  // The endpoint serves the model id over the OpenAI chat API.
  // E2E_MODEL_URL, E2E_MODEL and LLM_API_KEY override the local defaults.
  agents: {
    default: {
      model: createOpenAICompatible({
        name: 'openai-compatible',
        baseURL: process.env.E2E_MODEL_URL ?? 'http://127.0.0.1:11434/v1',
        apiKey: process.env.LLM_API_KEY,
      }).chatModel(process.env.E2E_MODEL ?? 'gpt-6-luna'),
      system: 'You are a thorough QA agent. Verify every outcome.',
    },
  },
  targets: [{
    engine: web(),
    app: {
      url: process.env.APP_URL ?? 'http://localhost:3000',
      // Or let the runner start the dev server:
      // command: { executable: 'npm', args: ['run', 'dev'] },
    },
  }, {
    name: 'electron',
    engine: electron({
      // The engine gives the app a minimal PATH; the dev sidecar starts with `uv`.
      env: { PATH: process.env.PATH ?? '' },
    }),
    app: {
      appPath: 'desktop',
      launchArguments: ['--no-update-check'],
    },
  }],
} satisfies E2EConfig;