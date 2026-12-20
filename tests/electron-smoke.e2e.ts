import { test } from '@e2e-dev/electron';
import { expect } from 'e2e';

// The Electron shell boots the app and its Python sidecar, so this stays a
// smoke: the window opens, the renderer is alive, and the viewer canvas exists.
// The app's own userData is the engine's per-attempt directory, so each test
// starts clean without touching real user data.
test('electron shell opens the viewer', { platforms: ['electron'] }, async ({ app, electron, screen }) => {
  await app.open();

  await expect(electron).toHaveTitle('BronchoRoute');
  await expect(screen.getByRole('heading', { name: /CASE/i })).toBeVisible();
  await expect(electron.locator('#c')).toBeVisible();
});