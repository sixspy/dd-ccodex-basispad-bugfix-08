window.SettleView = {
  props: ["batches"],
  emits: ["refresh"],
  data() { return { title: "日终结算", err: "", detail: null }; },
  methods: {
    async create() {
      this.err = "";
      try { await BasisAPI.createBatch({ title: this.title }); this.$emit("refresh"); }
      catch (e) { this.err = e.message; }
    },
    async lock(id) {
      this.err = "";
      try { await BasisAPI.lockBatch(id); this.$emit("refresh"); }
      catch (e) { this.err = e.message; }
    },
    async promote(id) {
      this.err = "";
      try { await BasisAPI.promoteBatch(id); this.$emit("refresh"); }
      catch (e) { this.err = e.message; }
    },
    // BUGFIX-08：封批快照跨表联查核，点开看每条 settle_items 与正式 mark 重算漂移
    async inspect(id) {
      this.err = "";
      try {
        this.detail = await BasisAPI.batchDetail(id);
      } catch (e) { this.err = e.message || "联查失败"; }
    },
    fmt(x) { return Number(x).toFixed(4); },
  },
  template: `
  <div>
    <div class="panel">
      <h3>新建结算批次</h3>
      <div class="row">
        <input v-model="title" style="max-width:280px" />
        <button class="btn" @click="create">生成草稿</button>
      </div>
      <div class="err" v-if="err">{{ err }}</div>
    </div>
    <div class="panel">
      <h3>结算批次</h3>
      <table>
        <thead><tr><th>编码</th><th>标题</th><th>状态</th><th>官方</th><th>费率条数</th><th>MTM合计</th><th>快照联查</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="r in batches" :key="r.id">
            <td>{{ r.code }}</td><td>{{ r.title }}</td><td>{{ r.status }}</td>
            <td>{{ r.official }}</td><td>{{ r.funding_count }}</td><td>{{ r.mtm_total }}</td>
            <td>
              <button class="btn secondary" @click="inspect(r.id)">联查快照</button>
            </td>
            <td>
              <button class="btn secondary" v-if="r.status==='draft'" @click="lock(r.id)">锁定</button>
              <button class="btn" v-if="r.status==='locked'" @click="promote(r.id)">升正</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel" v-if="detail">
      <h3>封批快照跨表联查 · {{ detail.code }}
        <span class="tag" :class="detail.snapshot_ok ? 'ok' : 'bad'" style="margin-left:8px">
          {{ detail.snapshot_ok ? "快照一致" : "快照漂移（假绿拦截）" }}
        </span>
      </h3>
      <p class="meta">
        封批 MTM 合计 {{ fmt(detail.mtm_total) }} ｜ 正式标记重算漂移
        <b :style="detail.snapshot_ok ? '' : 'color:var(--danger)'">{{ fmt(detail.mtm_drift) }}</b>
        （锁期改标整笔拒写，正式标记零增零改；漂移非零即暴露改口，禁止假绿）
      </p>
      <table>
        <thead><tr><th>簿</th><th>标的</th><th>封批MTM</th><th>正式标重算MTM</th><th>漂移</th></tr></thead>
        <tbody>
          <tr v-for="it in detail.items" :key="it.id">
            <td>{{ it.sleeve_id }}</td><td>{{ it.instrument_id }}</td>
            <td>{{ fmt(it.mtm_pnl) }}</td><td>{{ fmt(it.recomputed_mtm) }}</td>
            <td><span class="tag" :class="Math.abs(it.mtm_drift) < 1e-9 ? 'ok' : 'bad'">{{ fmt(it.mtm_drift) }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`
};
