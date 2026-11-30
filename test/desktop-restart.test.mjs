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

test('桌面重新初始化后，原线程的回信通过新管道到达一次', {skip:process.platform !== 'win32'}, async () => {
  const {spawnSync} = await import('node:child_process')
  const {fileURLToPath} = await import('node:url')
  const {sendDesktopMessage} = await import('../lib/codex-desktop-delivery.mjs')
  const home = mkdtempSync(join(tmpdir(),'magi-restart-inbox-'))
  const tools = join(home,'plugins/cache/openai-bundled/codex-app-tools/1.0.0')
  mkdirSync(tools,{recursive:true})
  writeFileSync(join(tools,'server.mjs'), [
    "import readline from 'node:readline'",
    "import net from 'node:net'",
    "for await (const line of readline.createInterface({input:process.stdin})) {",
    "  const req = JSON.parse(line)",
    "  if (!req.id) continue",
    "  if (req.method === 'tools/call') {",
    "    const socket = net.createConnection(process.env.CODEX_APP_TOOLS_PIPE_PATH)",
    "    socket.on('connect', () => socket.end(JSON.stringify(req.params.arguments)))",
    "    await new Promise((resolve,reject) => socket.once('end',resolve).once('error',reject))",
    "  }",
    "  console.log(JSON.stringify({id:req.id,result:{content:[]}}))",
    "}"
  ].join('\n'))
  const thread = randomUUID()
  const pipes = Array.from({length:2}, () => '\\\\.\\pipe\\codex-app-tools-' + randomUUID())
  const mcp = fileURLToPath(new URL('../lib/mcp-server.mjs',import.meta.url))
  const received = []
  for (const [i,pipe] of pipes.entries()) {
    const server = createServer(socket => {
      let body = ''
      socket.setEncoding('utf8').on('data', chunk => { body += chunk })
      socket.on('end', () => { received.push(JSON.parse(body)) })
    })
    await new Promise((resolve,reject) => server.once('error',reject).listen(pipe,resolve))
    try {
      const env = {...process.env, CODEX_HOME:home, HOME:home, USERPROFILE:home, CODEX_APP_TOOLS_PIPE_PATH:pipe}
      const init = spawnSync(process.execPath,[mcp],{env,encoding:'utf8',timeout:10000,
        input:JSON.stringify({jsonrpc:'2.0',id:1,method:'initialize',params:{}})+'\n'})
      assert.equal(init.status,0,init.stderr)
      assert.ok(JSON.parse(init.stdout).result.serverInfo.version)
      if (i === 0) registerDesktopTarget({thread,env,home})
      else {
        const target = desktopTarget(thread,home)
        assert.equal(target.pipe,pipe)
        await sendDesktopMessage({thread,target,message:'重启回信'})
      }
    } finally {
      await new Promise(resolve => server.close(resolve))
    }
  }
  assert.deepEqual(received,[{threadId:thread,prompt:'重启回信'}])
})
