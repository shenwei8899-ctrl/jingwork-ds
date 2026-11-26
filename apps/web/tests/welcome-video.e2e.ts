/** Keyless browser coverage for new-session media, real asset playback, and composer layout. */
import { mkdtemp, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium, type Browser, type Page } from 'playwright'
import { afterAll, beforeAll, describe, expect, it, onTestFailed } from 'vitest'
import {
  captureStableAria, compareOrRefreshGolden, fixtureUserPrompts, launchWebScaffold,
  webSnapshotMode, watchConsole, type WebScaffold,
} from './scaffold.ts'
import { connectFreshWorkspace, newEnglishPage, saveFailureShot, writeComposerDraft } from './support.ts'

const fixture = fileURLToPath(new URL('../../../snapshots/web/deepseek-messages-chat/session.v4.jsonl', import.meta.url))
const golden = fileURLToPath(new URL('./expected/welcome-video/composer.expected.md', import.meta.url))

describe('new-session welcome video', () => {
  let scaffold: WebScaffold
  let browser: Browser
  let page: Page
  let imageDir: string
  let tripwire: ReturnType<typeof watchConsole>

  beforeAll(async () => {
    imageDir = await mkdtemp(join(tmpdir(), 'jingwork-welcome-'))
    console.info(`Welcome video screenshots: ${imageDir}`)
    scaffold = await launchWebScaffold({ replayFixture: fixture, compareReplaySession: false })
    browser = await chromium.launch({ headless: true })
    page = await newEnglishPage(browser)
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    tripwire = watchConsole(page)
    await page.goto(scaffold.authenticatedUrl, { waitUntil: 'load' })
    await connectFreshWorkspace(page, scaffold.workspaceCwd, 'workspace-with-a-long-name-for-layout-checking')
  }, 120_000)

  afterAll(async () => {
    try {
      await browser?.close()
    } finally {
      await scaffold?.close()
    }
  })

  it('plays above the composer, fits narrow windows, and leaves when the conversation starts', async () => {
    onTestFailed(() => saveFailureShot(page, 'welcome-video'))
    const video = page.locator('video[poster*="jingwork-welcome"]')
    await video.waitFor()
    await expect.poll(() => video.evaluate((node: HTMLVideoElement) => node.currentTime), { timeout: 15_000 }).toBeGreaterThan(0)
    expect(await video.evaluate((node: HTMLVideoElement) => ({
      muted: node.muted, loop: node.loop, controls: node.controls, inline: node.playsInline,
      width: node.videoWidth, height: node.videoHeight, error: node.error?.message ?? null,
    }))).toEqual({ muted: true, loop: true, controls: false, inline: true, width: 640, height: 360, error: null })

    expect(await video.evaluate((node: HTMLVideoElement) => {
      const canvas = document.createElement('canvas')
      canvas.width = node.videoWidth
      canvas.height = node.videoHeight
      const context = canvas.getContext('2d')!
      context.drawImage(node, 0, 0)
      return {
        background: context.getImageData(8, 8, 1, 1).data[3],
        subject: context.getImageData(canvas.width / 2, canvas.height / 2, 1, 1).data[3],
      }
    })).toEqual({ background: 0, subject: 255 })

    await compareOrRefreshGolden(golden,
      await captureStableAria(page, '[data-composer-seat]', scaffold.workspaceCwd), webSnapshotMode())
    const input = page.locator('[data-composer-input][contenteditable="true"]')
    await writeComposerDraft(page, input, 'Draft stays available while resizing the new-session window')
    for (const width of [1280, 768, 767, 390]) {
      await page.setViewportSize({ width, height: 900 })
      const layout = await video.evaluate((node: HTMLVideoElement) => {
        const video = node.getBoundingClientRect()
        const card = document.querySelector('[data-composer-card]')!.getBoundingClientRect()
        const canvas = document.createElement('canvas')
        canvas.width = node.videoWidth
        canvas.height = node.videoHeight
        const context = canvas.getContext('2d')!
        context.drawImage(node, 0, 0)
        const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data
        let lastPaintedRow = 0
        for (let index = pixels.length - 1; index >= 3; index -= 4) {
          if (pixels[index]! > 16) {
            lastPaintedRow = Math.floor((index - 3) / 4 / canvas.width) + 1
            break
          }
        }
        const paintedBottom = video.top + lastPaintedRow / canvas.height * video.height
        return {
          touching: Math.abs(paintedBottom - card.top) <= 4,
          inside: video.left >= card.left && video.right <= card.right,
          fits: document.documentElement.scrollWidth <= innerWidth,
          ratio: video.width / video.height,
        }
      })
      expect(layout).toEqual({ touching: true, inside: true, fits: true, ratio: 16 / 9 })
      expect(await input.innerText()).toContain('Draft stays available')
      await page.screenshot({ path: join(imageDir, `${width}.png`) })
    }
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.screenshot({ path: join(imageDir, 'dark.png') })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.reload({ waitUntil: 'load' })
    await video.waitFor()
    expect(await video.evaluate((node: HTMLVideoElement) => node.currentSrc)).toBe('')
    expect(await video.evaluate((node: HTMLVideoElement) => node.paused)).toBe(true)
    await page.screenshot({ path: join(imageDir, 'reduced.png') })

    await page.setViewportSize({ width: 1280, height: 900 })
    const prompts = fixtureUserPrompts(await readFile(fixture, 'utf8'))
    await writeComposerDraft(page, input, prompts[0]!)
    await Promise.all([
      scaffold.whenTurnSettled(),
      page.getByRole('button', { name: 'Send message', exact: true }).click(),
    ])
    await video.waitFor({ state: 'detached' })
    await page.getByRole('button', { name: 'Stop', exact: true }).waitFor({ state: 'hidden' })
    expect(tripwire.warnings).toEqual([])
    expect(tripwire.pageErrors).toEqual([])
  })
})
