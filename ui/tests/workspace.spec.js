import { test, expect } from '@playwright/test';

test.describe('ZDGE workspace', () => {
  test('fresh install shows Spanish overview and language switcher', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('zdge.lang', 'es'));
    await page.goto('/');
    await expect(page.getByRole('navigation', { name: /Navegación principal/i })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Inicio' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Idioma' })).toBeVisible();
  });

  test('language switch moves the whole chrome to English', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('zdge.lang', 'es'));
    await page.goto('/');
    await page.getByRole('group', { name: 'Idioma' }).getByRole('button', { name: 'EN' }).click();
    await expect(page.getByRole('button', { name: 'Overview' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Sessions' })).toBeVisible();
    await expect(page.getByRole('navigation', { name: /Main navigation/i })).toBeVisible();
    await page.getByRole('group', { name: 'Language' }).getByRole('button', { name: 'ES' }).click();
    await expect(page.getByRole('button', { name: 'Inicio' })).toBeVisible();
  });

  test('main sections are reachable', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('zdge.lang', 'en'));
    await page.goto('/');
    const nav = page.getByRole('navigation', { name: /Main navigation/i });
    await nav.getByRole('button', { name: 'Sessions' }).click();
    await expect(nav.getByRole('button', { name: 'Game Mode' })).toBeVisible();
    await nav.getByRole('button', { name: 'Apps' }).click();
    await expect(page.getByRole('heading', { name: 'Apps' })).toBeVisible();
    await nav.getByRole('button', { name: 'Cleanup' }).click();
    await expect(page.getByRole('heading', { name: 'Cleanup' })).toBeVisible();
    await nav.getByRole('button', { name: 'Help' }).click();
    await expect(page.getByText(/never reads or writes game memory/i)).toBeVisible();
  });

  test('help lists safety guarantees and recovery steps', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('zdge.lang', 'en'));
    await page.goto('/');
    await page.getByRole('button', { name: 'Help' }).click();
    await expect(page.getByText(/never reads or writes game memory/i)).toBeVisible();
    await expect(page.getByRole('heading', { name: /If something went wrong/i })).toBeVisible();
  });

  test('narrow viewport keeps navigation usable', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.addInitScript(() => localStorage.setItem('zdge.lang', 'es'));
    await page.goto('/');
    await expect(page.getByRole('navigation')).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
    expect(overflow).toBeTruthy();
  });

  test('language choice is visible without scrolling the chrome', async ({ page }) => {
    await page.goto('/');
    const toggle = page.getByRole('group', { name: /Idioma|Language/i });
    await expect(toggle).toBeInViewport();
  });
});