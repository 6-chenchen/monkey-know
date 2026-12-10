<script setup lang="ts">
const apiBase = "/api/v1";
</script>

<template>
  <main class="page">
    <section class="hero">
      <p class="eyebrow">猴知了 · 前端工程</p>
      <h1>猴知了</h1>
      <p class="lead">前端工程已启动。</p>
      <p class="description">
        这是给前端同学使用的 Vue 3 + TypeScript + Vite 项目骨架。
        业务页面将在后续阶段实现。
      </p>

      <div class="status">
        <span class="dot" aria-hidden="true"></span>
        开发服务器运行中
      </div>

      <dl class="meta">
        <div>
          <dt>后端 API</dt>
          <dd><code>{{ apiBase }}</code></dd>
        </div>
        <div>
          <dt>代理配置</dt>
          <dd><code>frontend/.env.local</code></dd>
        </div>
        <div>
          <dt>变量</dt>
          <dd><code>VITE_API_PROXY_TARGET</code></dd>
        </div>
      </dl>

      <p class="hint">
        默认代理目标为 <code>http://127.0.0.1:8000</code>。
        两台电脑联调时，在 <code>.env.local</code> 中改为后端电脑的 WLAN IP。
      </p>
    </section>
  </main>
</template>
