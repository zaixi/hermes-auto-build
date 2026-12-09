# Hermes 1.0.0 候选镜像

## 推荐发布路径（审阅、授权后操作）

1. 使用**独立的 GitHub 仓库**（例如独立私有仓库 `<owner>/hermes-v1-sandbox`，不是 `zaixi/hermes-auto-build`，也不沿用其工作流配置）。从审阅后的候选 Git 提交导出源码，只保留候选 workflow。例如把 `REVIEWED_SHA` 替换为审阅过的完整 SHA：

   ```sh
   git archive --format=tar REVIEWED_SHA -- . \
     ':(exclude).github/workflows/build.yml' \
     ':(exclude).github/workflows/build-cloakbrowser.yml' \
     ':(exclude)tests/test_build_workflow.py' \
     ':(exclude)Dockerfile.cloakbrowser' \
     ':(exclude)scripts/cloakbrowser-*'
   ```

   将 tar 解到独立仓库工作目录，第一次推送前确认 `.github/workflows/` **只有** `build-candidate.yml`（若将来有更多 workflows，必须一并排除）。快照里若残留生产专用测试或资产，完整 `unittest discover` 会因缺少 `build.yml` 报错；只跑 `-p 'test_candidate*.py'`，或按上面的排除列表清理。候选镜像标签记录的是隔离仓库运行的 SHA；单独记录它对应的审阅源 SHA。不要导入生产 secrets、部署配置、数据卷或注册表权限。
2. 将隔离仓库的默认分支设为 `hermes/v1-candidate-ci`。确认默认分支上只有此候选 workflow，且 GHCR 的 `<owner>/<repo>-candidate` 是独立包，没有连接生产仓库或被生产订阅。无需 Docker Hub 写凭据；workflow 使用当前隔离仓库的 `GITHUB_TOKEN`，仅授予读取源码及写 Packages 的权限。首次创建的 GHCR 包默认是私有的；不要为测试改为公开或授予生产权限。
3. 对照审阅快照和隔离仓库分支 HEAD 后，手动派发（将 `OWNER/ISOLATED_REPO` 换成隔离仓库）：

   ```sh
   gh workflow run build-candidate.yml --repo OWNER/ISOLATED_REPO \
     --ref hermes/v1-candidate-ci -f base_tag=v1.0.0
   ```

4. 核对运行的 `headSha`、`publish` job 真实存在且为 `success`（没有 job 级 `if`，跳过不再显示为成功）、日志中的真实 smoke/compat 步骤，再从隔离的 GHCR 包读回候选标签和 digest。镜像路径形如 `ghcr.io/<owner>/<repo>-candidate:candidate-v1.0.0-<full-sha>-<run-id>-<run-attempt>`。只用该 digest 在隔离环境测试，不把候选连到部署，不修改 `latest`、`stable` 或正式版本标签。基座由可变 tag `v1.0.0` 引用；要复现请记录运行后读回的 digest，而不是只记 tag。

## 为什么不在原仓库派发

[GitHub 要求 `workflow_dispatch` 文件在默认分支存在](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow#configuring-a-workflow-to-run-manually)，因此只推原仓库的候选分支再用 `--ref` 并不足够。不要改原仓库的 `main`，也不要临时把原仓库默认分支切到候选分支：原 `build.yml` 的定时任务会在默认分支运行并可发布正式版本和 `latest`。当前候选 job 还会显式拒绝在原仓库内运行。

没有隔离仓库时，另一方案是另行审阅并授权一个仅匹配候选分支的 `push` workflow，固定 `v1.0.0`、继续使用独立包；显式推送会直接成为运行触发，失去严格的手动派发边界。当前没有启用该方案。

## 验证范围

候选 workflow 不调用生产版本探测或发布流程。它先检查候选标签、候选 workflow 和现有镜像兼容测试，再无缓存构建原 `Dockerfile`（`linux/amd64`）；在镜像内仍运行 sealed PM 探针、真实依赖/CLI/浏览器 smoke 和 PM 工具暂存验证。BuildKit 仅在这些门禁成功后导出候选。离线可用 `python3 -B -m unittest discover -s tests -p 'test_candidate*.py' -v` 检验标签和发布边界。离线结果不代表实际镜像、runner、GHCR 发布或部署已验证。
