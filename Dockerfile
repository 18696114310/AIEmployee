# py3.12 slim，容器里只装运行依赖；定义层（06-experts 等）随镜像带一份默认值，
# 运行期改动落在 compose 里挂的卷上，镜像更新不会覆盖它们。
FROM python:3.12-slim

# 容器里没有 .git，版本只能靠构建时写进去的变量。
# 这三个值由 CI（.github/workflows/docker.yml）从 git 提交里取。
ARG APP_VERSION=0.0.0
ARG APP_COMMIT=unknown
ARG APP_BUILD_TIME=
ARG APP_IMAGE_REF=

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_MODE=image \
    APP_VERSION=${APP_VERSION} \
    APP_COMMIT=${APP_COMMIT} \
    APP_BUILD_TIME=${APP_BUILD_TIME} \
    APP_IMAGE=${APP_IMAGE_REF} \
    AIEMPLOYEE_DATA_DIR=/data

WORKDIR /app

# 依赖单独一层，改代码不用重装包。
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 定义层在镜像里另存一份。运行期这些目录会被命名卷盖住，卷又只在第一次创建时
# 拷一次镜像内容，之后仓库里新加的项目/专家卡进不去——web/seed.py 启动时从这个
# 副本补种，补的是「卷里没有、历史上也没见过」的文件，不覆盖用户改过的。
RUN mkdir -p /opt/aiemployee-defaults/07-assets \
    && cp -a 06-experts 08-staffing 10-projects /opt/aiemployee-defaults/ \
    && cp -a 07-assets/positions 07-assets/sop 07-assets/policies \
             07-assets/skills 07-assets/registry /opt/aiemployee-defaults/07-assets/

# 运行期不以 root 干活：业务进程统一降到 app（10001）。但容器得先以 root 起步，
# 由 entrypoint 把命名卷里的属主交还给 app——卷里的文件可能来自旧镜像（root）或
# 从宿主机拷进来（uid 1000），否则写得动的只有读权限，改部长会 WRITE_FAILED。
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data \
    && chmod +x /app/ops/entrypoint.sh \
    && chown -R app:app /app /data /opt/aiemployee-defaults

ENTRYPOINT ["/app/ops/entrypoint.sh"]

EXPOSE 8000

# 只打一个读 yaml 的轻接口，别拿会走网络的版本接口做探针。
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request;(lambda r: r)(urllib.request.urlopen('http://127.0.0.1:8000/api/projects', timeout=4))"

LABEL org.opencontainers.image.title="AIEmployee 控制台" \
      org.opencontainers.image.description="AI 员工控制台：专家在岗、流程留痕、规则与审计" \
      org.opencontainers.image.source="https://github.com/18696114310/AIEmployee" \
      org.opencontainers.image.version=${APP_VERSION} \
      org.opencontainers.image.revision=${APP_COMMIT} \
      org.opencontainers.image.created=${APP_BUILD_TIME}

CMD ["uvicorn", "gateway:app", "--host", "0.0.0.0", "--port", "8000", "--app-dir", "web"]
