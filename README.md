# PersonalAI · 私人资料库 P0

一台 NAS 保存文本与问答，一台 Windows 电脑按需运行本地模型。电脑关机时可以保存、搜索、提问和取消。登录 Windows 并启动节点后，问题会依次处理。浏览器可以中途关闭。

**首版边界**：单人、单个计算节点、纯文本。链接只用于溯源，不抓网页。每个问题只发送当前版本原文和问题，不附带上轮问答。原文最多 6000 字符，问题最多 1000 字符。模型引文须是原文中的连续字符串，否则隐藏该回答。引文存在不代表论证正确。暂不支持附件、语义搜索、自动记忆、定时简报、唤醒、云端兜底和桌面控制。

## 1. 先准备 NAS

使用有 Compose 的 Docker 主机。将本项目放在独立、可持久保存的目录，不要替换正在使用的旧服务。以下命令在项目根目录执行。先用模拟资料测试。

**从旧版升级**：先停止旧容器，另存原目录，包括数据卷、配置和原代码版本。新目录保留旧库的副本 `data/tasks.db`，如果库使用 WAL 也保留配套文件。首次启动会自动迁移，旧任务出现在「历史文本任务」。迁移前的待执行任务仍可能执行。旧共享令牌不再适用，必须更新服务和节点。不要提交 .env、数据库、备份或密钥。

如果主机有 Python 3.11+，用以下命令初始化。把示例网址替换成浏览器实际使用的 HTTPS 地址，包含非默认端口，不带路径。此命令拒绝覆盖已有 .env。

```sh
python3 manage.py init https://assistant.example.invalid
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

没有 Python 时，可以先在可信设备运行相同的初始化命令，私下将生成的 .env 放到 NAS 项目根目录，并限制文件权限。或用密码管理器生成两个不同的 40 字符以上随机字母数字串，按 .env.example 填写。浏览器使用 PERSONALAI_USER_TOKEN，计算节点只使用 PERSONALAI_WORKER_TOKEN。不要把两者放入网址、工单或聊天。

### 远程接入

- 容器仅发布到宿主机 127.0.0.1:8000。先在 NAS 本机验证 /health，再配置可信私网内的 HTTPS 反向代理，目标为 http://127.0.0.1:8000。保留原始 Origin，不要改写成内部地址。代理若在另一个容器内应改用内部容器网络。只做本机测试可把初始化地址设为 http://127.0.0.1:8000。
- 现有 NAS 管理入口不一定能转发这个应用。不要直接转发 8000、11434 或管理端口到公网。优先限制到私有网络。需要远程接入时，在外层配置多因素认证、访问范围、速率和请求大小限制。应用本身只提供单人密钥登录，不内置 MFA。
- 计算节点访问 /worker/ 路径须使用有效 HTTPS 证书，且不能被重定向到网页登录页。建议通过家庭私网访问并在代理上限定来源。节点凭证不能查询个人记录，但节点必然可以读取分配给它的内容。应用只支持一个可信节点。
- 反向代理配置的服务域名与 PERSONALAI_ORIGIN 必须完全一致。启动单个应用进程，登录会话保存在内存，12 小时到期，服务重启后重新登录。更换密钥后用 `docker compose up -d --force-recreate` 重建服务。更换节点密钥时重新配置 Windows。
- 登录后先在电脑关机时保存一篇测试笔记。页面显示排队中即表示任务已写入 NAS。

## 2. Windows 计算节点

在个人电脑上解压相同版本，固定目录。安装 Python 3.11+（含 py 启动器）及 Ollama。按 [Ollama 本地模式说明](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features) 设置用户环境变量 OLLAMA_NO_CLOUD=1，完全退出并重启 Ollama，确认本地模式。保持模型接口只监听本机。下载模型需要网络，运行时不需要云 API 密钥。

在 Windows PowerShell 中运行：

```powershell
ollama pull qwen2.5:7b
.\start-worker.ps1 -Configure -Server https://assistant.example.invalid
```

用实际服务器地址替换示例。按提示输入**节点密钥**。首次运行创建用户专用虚拟环境，安装 requests，并将配置保存在当前用户的 LocalAppData 下，密钥使用 Windows 用户身份保护。前台窗口保持运行，Ctrl+C 停止。以后运行 `.\start-worker.ps1` 即可。可重新配置时加 `-Model` 指定已下载的其他本地模型。若机器限制运行脚本，请遵循设备的执行策略。

- 可选登录自启：停止前台实例，执行 `.\start-worker.ps1 -AutoStart`，会创建当前用户启动快捷方式并运行节点。取消自启用 `.\start-worker.ps1 -RemoveAutoStart`，不会停止已运行实例。移动项目后需重新设置快捷方式。
- 要暂停领取，在 worker.py 旁创建空文件 worker.pause，恢复时移除该文件。暂停不强制打断当前推理。模型不可用时不领取新任务。
- 显示“电脑离线”时，检查 Windows 是否已登录、节点是否启动、证书、密钥和代理地址。显示“模型不可用”时检查 Ollama 与模型名。单任务领取期 15 分钟，处理期间约每 12 秒续租，失联后在租约到期且节点重连时回收。计算最多尝试 3 次。取消后拒绝迟到结果，本地推理可能继续到结束。

## 3. 最短验收路径

1. 先不启动计算节点。用浏览器保存“因维护时间不足，暂缓做游戏。”并提问“为什么暂缓？”。搜索“维护”应能找到原文。
2. 关闭网页，重启应用容器。重新登录后应仍有这条记录。启动 Windows 节点。
3. 在其他终端登录，打开笔记，检查回答和引用。点击引用定位原文。问“预算是多少？”时应检查是否错误推断了金额。
4. 编辑笔记保存新版本。旧版问答留在历史版本，旧版未完成任务取消。删除会清除全部版本和关联任务，备份需要按保留策略另行处理。

## 4. 备份和隔离恢复

在项目根目录执行。快照文件名必须唯一。以下以示例文件名说明流程。

```sh
docker compose exec -T core python manage.py backup /data/backups/snap-001.db
```

将快照和**持续更新的** data/tasks.deletions 删除清单独立加密保存。清单只包含编号和版本。删除发生后也需更新异机清单，旧清单无法阻止之后删除的内容被恢复。快照包含个人正文，密钥应单独保管。建议用 NAS 计划任务定期备份、校验并保留 7 份日备份和 4 份周备份，当前没有自动轮换。

恢复时停止服务，将快照和最新清单放到隔离的恢复工作目录，挂载到 /data，指定全新的输出文件。以下命令在**独立的恢复项目副本**中执行，确保 ./data 与正式目录不同。

```sh
docker compose run --rm --no-deps core python manage.py restore /data/snap-001.db /data/latest.deletions /data/tasks.db
```

恢复会重放清单、移除节点状态并作废运行中的领取凭证。先在隔离环境启动，确认保留的笔记、历史版本和删除情况，再切换入口。不要让节点同时接入两个实例。清单缺失时恢复工具拒绝继续。备份工具不会从已删除的历史快照中清除数据。

## 5. 验证与维护

```sh
python -m pip install -r requirements.txt httpx requests playwright
python -m unittest -v test_p0
python -m playwright install chromium
python browser_test.py
```

浏览器测试会启动临时本地数据库、真实 HTTP 服务、计算程序和独立浏览器会话，只替换模型推理。测试数据不使用正式配置。CI 还检查 JavaScript、PowerShell 语法，在 Linux 上实际启动 Compose，并在 Windows 临时目录中用测试凭证验证启动器的首次配置和再次启动。运行测试不能证明特定 NAS 反向代理或本地模型的回答质量。

核心文件：server.py 处理身份和任务，database.py 处理迁移和删除，worker.py 处理推理与续租，manage.py 初始化和恢复，static/ 提供免构建网页。
