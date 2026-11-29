import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:net'
import { randomUUID } from 'node:crypto'
import { mkdtempSync, mkdirSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { registerDesktopInstance, registerDesktopTarget, desktopTarget } from '../lib/codex-desktop-delivery.mjs'

test('重启后已登记线程使用唯一在线实例，多个候选时停止', {skip:process.platform !== 'win32'}, async () => {
  const home = mkdtempSync(join(tmpdir(),'magi-instance-'))
  const tools = join(home,'plugins/cache/openai-bundled/codex-app-tools/1.0.0')
  mkdirSync(tools,{recursive:true})
  writeFileSync(join(tools,'server.mjs'),'')
  const pipes = Array.from({length:3}, () => '\\\\.\\pipe\\codex-app-tools-' + randomUUID())
  const thread = randomUUID()
  registerDesktopTarget({thread,home,env:{CODEX_APP_TOOLS_PIPE_PATH:pipes[0]}})
  const servers = []
  try {
    for (const pipe of pipes.slice(1)) {
      const server = createServer()
      await new Promise((resolve,reject) => server.once('error',reject).listen(pipe,resolve))
      servers.push(server)
      registerDesktopInstance({CODEX_APP_TOOLS_PIPE_PATH:pipe},home)
      if (servers.length === 1) {
        assert.equal(desktopTarget(thread,home).thread,thread)
        assert.equal(desktopTarget(thread,home).pipe,pipe)
        assert.throws(() => desktopTarget(randomUUID(),home))
      }
    }
    assert.throws(() => desktopTarget(thread,home), /无法唯一确定/)
  } finally {
    await Promise.all(servers.map(s=>new Promise(resolve=>s.close(resolve))))
  }
  assert.throws(() => desktopTarget(thread,home), /无法唯一确定/)
})
