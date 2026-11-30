#!/usr/bin/env node
import { sessionGroup, namedGroup, directGroup, projectKey } from './session-group.mjs'
import { readBinding, bindSession } from './session-binding.mjs'
import { randomUUID } from 'node:crypto'
import { existsSync, realpathSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { spawnSync } from 'node:child_process'
import { dshHome } from './home.mjs'
import { callerThread, registerDesktopTarget, sendDesktopMessage } from './codex-desktop-delivery.mjs'

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/
const root = join(homedir(), '.magi', 'messages')
function address(value) {
  const [host, session, ...extra] = String(value).split('/')
  if (extra.length || !['codex','dsh','antigravity'].includes(host) ||
      !uuid.test(host === 'dsh' && session?.startsWith('session-') ? session.slice(8) : session) ||
      (host === 'dsh' && !session.startsWith('session-'))) throw Error('需要 客户端/完整会话ID')
  return {host, session}
}
function record(id, suffix, data) {
  writeFileSync(join(root,id+suffix),JSON.stringify(data),{flag:'wx',mode:0o600})
}
const verifiedAntigravity = Symbol('已核对宿主工具事件')
export async function routeMessage({from,to,replyTo,text,project,group,broadcast,crossGroup}, metadata={}, verification) {
  // DSH 工具进程可能继承启动桌面程序时的 Codex 环境；只有请求元数据能覆盖当前宿主。
  const thread = process.env.DSH_SESSION_ID ? callerThread(metadata, {}) : callerThread(metadata)
  const current=thread ? 'codex/'+thread : process.env.DSH_SESSION_ID ? 'dsh/'+process.env.DSH_SESSION_ID : null
  from ??= current
  if(current && current!==from) throw Error('发送地址与宿主会话不一致')
  if (address(from).host === 'antigravity' && verification !== verifiedAntigravity) {
    throw Error('Antigravity 发件需要宿主工具事件')
  }
  if(typeof text!=='string'||!text.trim()||Buffer.byteLength(text)>48000) throw Error('正文为空或超过大小限制')
  if (!current && verification !== verifiedAntigravity) throw Error('发送需要宿主会话身份')
  if (crossGroup !== undefined && (replyTo !== undefined || group !== undefined || broadcast === true)) {
    throw Error('crossGroup 仅用于明确要求的跨组定向发送')
  }
  if (group !== undefined || broadcast === true) {
    if (to !== undefined || replyTo !== undefined || (group !== undefined && project !== undefined)) {
      throw Error('广播不能同时指定收件地址、回复编号或覆盖显式组的项目')
    }
    if (group === undefined && !current && verification !== verifiedAntigravity) throw Error('默认广播需要宿主会话身份')
    const config = group === undefined ? sessionGroup(from, project) : namedGroup(group)
    if (!config) throw Error('当前会话没有登记三方组')
    group = config.name
    const members = config.members
    if (!members.includes(from)) throw Error('发件会话不在广播组中')
    if (thread) registerDesktopTarget({thread})
    mkdirSync(root, {recursive:true, mode:0o700})
    const broadcastId = randomUUID()
    const copies = members.filter(member => member !== from)
      .map(to => ({to, id:randomUUID()}))
    record(broadcastId, '.broadcast.json', {group, from, text, copies, at:new Date().toISOString()})
    const deliveries = await Promise.all(copies.map(async ({to, id}) => {
      try {
        return await deliver({from, to, text, project:config.project, id, broadcastId})
      } catch (error) {
        return {id, to, status:'unconfirmed', detail:error.message}
      }
    }))
    const result = {broadcastId, group, from, deliveries}
    record(broadcastId, '.broadcast-result.json', result)
    return result
  }
  if(replyTo!==undefined) {
    if(to!==undefined||!uuid.test(replyTo)) throw Error('回复只接受原消息 ID')
    const original=JSON.parse(readFileSync(join(root,replyTo+'.json'),'utf8'))
    if(original.to!==from) throw Error('只有原收件会话可以回复')
    to=original.from
    project=original.project
  } else {
    const targetGroup = directGroup(from, to, crossGroup)
    if (targetGroup && (from.startsWith('dsh/') || to?.startsWith('dsh/'))) {
      if (project && projectKey(project) !== projectKey(targetGroup.project)) throw Error('项目与目标组登记不一致')
      project = targetGroup.project
    }
  }
  if(thread) registerDesktopTarget({thread})
  return deliver({from, to, text, project, replyTo, id:randomUUID()})
}

async function deliver({from, to, text, project, replyTo, id, broadcastId}) {
  const sender = address(from)
  const target=address(to)
  if(target.host===sender.host) throw Error('请选择另一个客户端')
  if((sender.host==='dsh'||target.host==='dsh') && (typeof project!=='string'||!project.trim())) throw Error('需要 DSH 工作区路径')
  const entry=fileURLToPath(import.meta.url).replaceAll('\\','/')
  let windows
  let replyCommand = 'node "' + entry + '" reply ' + id + ' "<正文>" ' + to
  if (target.host === 'antigravity') {
    const configPath = join(homedir(), '.magi', 'antigravity-windows.json')
    windows = JSON.parse(readFileSync(configPath, 'utf8'))
    if (!Array.isArray(windows.sessions) || !windows.sessions.includes(target.session)) {
      throw Error('目标会话尚未登记为 Antigravity Windows 会话')
    }
    replyCommand = 'python "' + windows.helper + '" reply ' + id + ' "<正文>"'
  }
  mkdirSync(root,{recursive:true,mode:0o700})
  record(id,'.json',{id,from,to,project,replyTo,broadcastId,at:new Date().toISOString()})
  const labels = {codex: 'Codex', dsh: 'DSH', antigravity: 'Antigravity'}
  const heading = `[${labels[sender.host]}-${broadcastId ? '广播' : labels[target.host]}]`
  const body=heading+'\n'+text+'\n\n如需回复原发送会话，请执行 '+replyCommand
  if(target.host==='codex') await sendDesktopMessage({thread:target.session,message:body})
  if(target.host==='dsh') {
    const cfg=JSON.parse(readFileSync(join(dshHome(),'magi.json'),'utf8'))
    const res=await fetch('http://127.0.0.1:'+cfg.port+'/ask',{method:'POST',signal:AbortSignal.timeout(30000),headers:{authorization:'Bearer '+cfg.token,'content-type':'application/json'},body:JSON.stringify({project,session:target.session,question:body,mode:'steer',message_format:'magi-message-v1'})})
    const ack=await res.json()
    if(!res.ok||!ack.ok||ack.session_id!==target.session) throw Error('DSH 未确认目标会话')
  }
  if (windows) {
    const result = spawnSync(windows.python, [windows.transport, 'client'], {
      input: JSON.stringify({session: target.session, body}),
      encoding: 'utf8', timeout: 40000, windowsHide: true
    })
    if (result.error || result.status !== 0 || JSON.parse(result.stdout).accepted !== true) {
      throw Error('Windows Sidecar 未确认投递，请核对目标会话入站记录')
    }
  }
  record(id,'.accepted',{at:new Date().toISOString()})
  return {id,from,to,status:'accepted'}
}
const entry = process.argv[1]
if (entry && existsSync(entry) && pathToFileURL(realpathSync(entry)).href === import.meta.url) {
  const args = process.argv.slice(2)
  const crossGroup = args[0] === 'send-cross' ? args.splice(0, 2)[1] : undefined
  if (crossGroup !== undefined) args.unshift('send')
  const [action, dest, text, from, project] = args
  if(action==='antigravity-request') {
    const request=JSON.parse(readFileSync(0,'utf8'))
    if(!String(request.from).startsWith('antigravity/')) throw Error('需要 Antigravity 来源')
    const proof = request.proof
    if (!proof || !uuid.test(proof.session) || !Number.isSafeInteger(proof.step) ||
        proof.step < 1 || request.from !== 'antigravity/' + proof.session) throw Error('缺少有效宿主来源')
    const verifier = fileURLToPath(new URL('./antigravity_provenance.py', import.meta.url))
    const linux = '/mnt/' + verifier[0].toLowerCase() + verifier.slice(2).replaceAll('\\','/')
    const nativeConfig = new URL('../native-paths.json', import.meta.url)
    const native = existsSync(nativeConfig) ? JSON.parse(readFileSync(nativeConfig, 'utf8')) : null
    const check = spawnSync(native ? native.python : 'wsl.exe', native ? [verifier, 'verify'] : ['-d','Ubuntu','--','python3',linux,'verify'], {
      input:JSON.stringify(request), encoding:'utf8', timeout:18000, windowsHide:true
    })
    if (check.status !== 0) throw Error('宿主会话记录与请求不匹配，已停止投递')
    mkdirSync(root, {recursive:true, mode:0o700})
    record(proof.session + '-' + proof.step, '.claimed', {at:new Date().toISOString()})
    let result
    if (request.operation === 'bind') {
      result = await bindSession(request)
    } else {
      if (request.operation === 'tell') {
        const binding = readBinding(request.from)
        request.to = binding.to
        request.project = binding.project
      }
      result = await routeMessage(request, {}, verifiedAntigravity)
    }
    console.log(JSON.stringify(result))
  } else {
    if (action === 'broadcast' && text === undefined) {
      console.log(JSON.stringify(await routeMessage({broadcast:true, text:dest})))
    } else {
      const field = {send:'to', reply:'replyTo', broadcast:'group'}[action]
      if (!['send','reply','broadcast'].includes(action)) throw Error('请选择 send、reply 或 broadcast')
      console.log(JSON.stringify(await routeMessage({[field]:dest, text, from, project, crossGroup})))
    }
  }
}
