// Records a paced, single-take showcase video of the incident story (for people, not for assertions).
// Usage: BASE=http://127.0.0.1:8100 VIDEO=dir node e2e-so/showcase.mjs   (start from a fresh demo)
import { chromium, request } from 'playwright'

const BASE = process.env.BASE || 'http://127.0.0.1:8100'
const PW = 'Spectrum!Demo2026'
const b = await chromium.launch({ ...(process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {}), args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] })
const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, bypassCSP: true, recordVideo: { dir: process.env.VIDEO || 'video', size: { width: 1440, height: 900 } } })
const p = await ctx.newPage()
const wait = (ms) => p.waitForTimeout(ms)
const glide = async (pts, steps = 30, pause = 250) => { for (const [x, y] of pts) { await p.mouse.move(x, y, { steps }); await wait(pause) } }
const type = async (sel, text) => { await p.click(sel); await p.keyboard.type(text, { delay: 45 }) }

// sign-in: the world opens from deep navy, the card rises; the pointer moves the sculpture's layers
await p.goto(`${BASE}/login`); await wait(4200)
await glide([[300, 600], [700, 420], [520, 300], [420, 560]], 40, 300)
await type('#email', 'editor@cox.com'); await type('#password', PW); await wait(400)
await p.click('button[type=submit]'); await p.waitForURL('**/horizon'); await wait(3600)

// Horizon: the real portfolio is the ring around the core; hover a node, then scroll into the chapters
await glide([[900, 380], [1150, 300], [1250, 460], [1050, 420]], 40, 450)
await p.mouse.wheel(0, 760); await wait(2200)
await p.mouse.wheel(0, -760); await wait(1500)

// module experiences
await p.click('a[href="/monitor/exceptions"]'); await p.waitForSelector('[aria-label^="Contact Dictionary:"]', { timeout: 30000 }); await wait(2600)
await p.click('[aria-label^="Contact Dictionary:"]'); await p.waitForSelector('[data-testid=investigation] >> text=Runs today'); await wait(3200)
await p.keyboard.press('Escape'); await wait(500)
await p.click('a[href="/monitor/exports"]'); await p.waitForSelector('[data-testid=transfer-labor-extract-s3]'); await wait(3200)
await p.click('a[href="/monitor/volumes"]'); await p.waitForSelector('text=Anomalies found'); await wait(2500)
await p.locator('section[aria-labelledby=anlist] button').first().click(); await wait(2600)
await p.click('a[href="/intelligence/reliability"]'); await p.waitForSelector('.react-flow__node', { timeout: 40000 }); await wait(3500)
await p.click('a[href="/horizon"]'); await wait(2500)
await p.mouse.wheel(0, 900); await wait(1500)

// open the zero-volume incident
await p.click('text=Contact Dictionary: zero rows loaded'); await p.waitForSelector('[data-testid=timeline]'); await wait(2200)
await p.mouse.wheel(0, 420); await wait(1400); await p.mouse.wheel(0, -420); await wait(600)
await p.click('[data-testid=ack]'); await wait(900); await p.click('[data-testid=investigate]'); await wait(900)

// ask why: watch it stream
await p.click('[data-testid=ask-why]')
await p.waitForSelector('[data-testid=assistant-turn] >> text=How was this determined?', { timeout: 30000 }); await wait(1500)
await p.click('text=How was this determined?'); await wait(1200)
await p.locator('[data-testid=copilot] .scroll-thin').first().evaluate((el) => el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })); await wait(2200)
await p.click('button[aria-label="Close Analyst"]'); await wait(600)

// propose, then a second person approves (through the API, as another user), recover, verify, close
await p.click('[data-testid=propose]'); await p.waitForSelector('[data-testid=action-rerun_load]'); await wait(2500)
const admin = await request.newContext({ baseURL: BASE, extraHTTPHeaders: { 'X-SO-Client': 'web', 'X-EH-Env': 'DEV' } })
await admin.post('/api/v1/auth/login', { data: { email: 'admin@cox.com', password: PW } })
const csrf = (await admin.storageState()).cookies.find((c) => c.name === 'so_csrf').value
const items = (await (await admin.get('/api/v1/so/approvals')).json()).items
for (const a of items) await admin.post(`/api/v1/so/actions/${a.action_id}/decide`, { data: { approve: true, comment: 'Approved by Avery' }, headers: { 'X-CSRF-Token': csrf } })
await p.reload(); await p.waitForSelector('[data-testid=execute]:not([disabled])'); await wait(1500)
await p.click('[data-testid=execute]'); await wait(1200)
await p.waitForSelector('[data-testid=verify]:not([disabled])', { timeout: 30000 }); await wait(1500)
await p.click('[data-testid=verify]'); await p.waitForSelector('[data-testid=close]'); await wait(2600)
await p.click('[data-testid=close]'); await wait(1400)

// back on Horizon: the sphere has calmed down
await p.goto(`${BASE}/horizon`); await wait(3500)
await glide([[900, 380], [1250, 300]], 40, 400); await wait(1500)
await p.goto(`${BASE}/intelligence/reports`); await wait(800); await p.click('[data-testid=gen-pdf]'); await wait(2500)
await ctx.close(); await b.close()
console.log('recorded')
