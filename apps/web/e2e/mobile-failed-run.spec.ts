import { expect, type Page, test } from '@playwright/test';

import { expectNoSeriousAxeViolations } from './helpers/axe';

const EMAIL = process.env.PLAYWRIGHT_ADMIN_EMAIL ?? 'admin@example.com';
const PASSWORD = process.env.PLAYWRIGHT_ADMIN_PASSWORD ?? 'analog';

// The phone flow Prism is used for: follow a CI link to a failed run and see why.
test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

async function login(page: Page) {
  await page.goto('/login');
  await page.fill('input[type=email]', EMAIL);
  await page.fill('input[type=password]', PASSWORD);
  await page.click('button[type=submit]');
  await page.waitForURL((url) => url.pathname === '/');
}

async function expectNoSidewaysScroll(page: Page) {
  const [scroll, viewport] = await page.evaluate(() => [
    document.documentElement.scrollWidth,
    window.innerWidth,
  ]);
  expect(scroll).toBeLessThanOrEqual(viewport);
}

test('open a failed run on a phone and read why it failed', async ({ page }) => {
  await login(page);

  // Runs render as cards on a phone; open the first one that failed.
  await page.goto('/projects/audio');
  const runs = page.getByRole('list', { name: 'Runs' });
  await expect(runs).toBeVisible();
  await expectNoSidewaysScroll(page);
  await runs
    .locator('li', { hasText: /\d+ fail/ })
    .first()
    .getByRole('link')
    .click();
  await page.waitForURL(/\/runs\//);

  // The run page leads with the failures; tapping one opens the case.
  const failures = page.getByRole('region', { name: 'Failures' });
  await expect(failures).toBeVisible();
  await expectNoSidewaysScroll(page);
  await failures.getByRole('button').first().click();
  await expect(page.getByText('Traceback', { exact: true })).toBeVisible();
  await expectNoSidewaysScroll(page);
  await expectNoSeriousAxeViolations(page);
});
