# Hermes 候选镜像

`build-candidate.yml` 用当前 `Dockerfile` 针对指定的上游 release tag 构建，并向
Docker Hub 推送**唯一一个**带运行标识的标签。它不写 `latest`、不写正式版本号、不触发部署。

## 派发

workflow 放在 `main` 上，因为 GitHub 只允许在默认分支派发手动 workflow。在这里是安全的：

- `build.yml`（生产发布）只由 `schedule` 和 `workflow_dispatch` 触发，**push 不会启动它**；
- `build-cloakbrowser.yml` 虽然监听 `push: main`，但限定 `Dockerfile.cloakbrowser`、
  `scripts/cloakbrowser-entrypoint.sh`、`scripts/cdp-proxy.conf` 和它自己四个路径，
  改候选 workflow、`scripts/candidate_image_ref.py`、`tests/test_candidate_*.py`
  或 `Dockerfile` 都不会命中。

> **不要手动派发 `build.yml`**，除非你确实要发布：它会推版本号和 `latest`。
> 手动出一个试用镜像是 `build-candidate.yml`。

```sh
gh workflow run build-candidate.yml --repo zaixi/hermes-auto-build \
  --ref main -f base_tag=v1.0.0
```

守卫步骤在以下任一情况以非零退出：事件不是 `workflow_dispatch`、ref 不是
`refs/heads/main`、仓库不是 `zaixi/hermes-auto-build`。它写成 `run:` 步骤而不是
job 级 `if:`，因为被跳过的 job 仍会把整次运行报成 `success`。

## 结果

唯一被推送的引用是
`docker.io/<DOCKERHUB_USERNAME>/hermes-agent:candidate-<base>-<sha12>-<run>-<attempt>`。

标签只保留 12 位 SHA，因为 Docker Hub 的 tag 上限是 128 字符，唯一性由 run id 和
attempt 保证。基座用的是可变 tag，所以要复现就记录回读到的 digest，而不是只记 tag。

```sh
gh run view <run-id> --repo zaixi/hermes-auto-build --json headSha,conclusion,jobs
```

必须确认 `publish` job 真实执行且每一步都是 success——不能只看 `conclusion`。

## 验证范围

候选 workflow 不调用生产版本探测或发布流程：先跑候选标签、候选 workflow 契约和现有镜像
兼容测试，再无缓存构建原 `Dockerfile`（`linux/amd64`），镜像内仍执行 sealed PM 探针、
真实依赖/CLI/浏览器 smoke 和 PM 工具暂存验证；全部通过后才推一个候选标签。

离线可用 `python3 -B -m unittest discover -s tests -p 'test_candidate*.py' -v`
检验标签与发布边界。离线通过不代表镜像、runner 或 registry 发布已验证。

## 拿到候选之后

按 digest 拉到隔离环境，核对版本、CLI 工具、导入、PM 漂移和浏览器渲染，并证明生产容器的
`Id` 与 `StartedAt` 未变。**发布不等于部署**：替换生产镜像是另一个需要单独批准的变更。
