window.MarksView = {
  props: ["rows", "mtm", "instruments", "batches"],
  emits: ["refresh"],
  data() {
    return { form: { instrument_id: "", mark: "", index_price: "" }, err: "" };
  },
  computed: {
    // BUGFIX-08 锁标修锚：锁期禁写以服务端 409 为最终闸，页面仅如实呈现锁态
    lockedBatch() {
      return (this.batches || []).find((b) => b.status === "locked") || null;
    },
  },
  methods: {
    async save() {
      this.err = "";
      if (this.lockedBatch) {
        this.err = `结算批次 ${this.lockedBatch.code} 锁定中，禁止改标记价（锁期改标整笔拒写）`;
        return;
      }
      try {
        await BasisAPI.upsertMark({
          instrument_id: Number(this.form.instrument_id),
          mark: Number(this.form.mark),
          index_price: Number(this.form.index_price),
        });
        this.$emit("refresh");
      } catch (e) { this.err = e.message; }
    }
  },
  template: `
  <div>
    <div class="panel">
      <h3>更新标记价</h3>
      <div class="err" v-if="lockedBatch" style="margin:0 0 10px">
        🔒 结算批次 {{ lockedBatch.code }} 锁定中：标记价写路径封禁，正式标记零增零改；解锁后方可写入。
      </div>
      <div class="form-grid">
        <div><label>标的</label>
          <select v-model="form.instrument_id" :disabled="!!lockedBatch"><option value="">选择</option>
            <option v-for="i in instruments" :value="i.id">{{ i.symbol }}</option></select></div>
        <div><label>标记价</label><input v-model="form.mark" :disabled="!!lockedBatch" /></div>
        <div><label>指数价</label><input v-model="form.index_price" :disabled="!!lockedBatch" /></div>
      </div>
      <div class="row">
        <button class="btn" @click="save" :disabled="!!lockedBatch">
          {{ lockedBatch ? "锁期禁写" : "写入" }}
        </button>
        <span class="tag" :class="lockedBatch ? 'bad' : 'ok'" style="margin-left:10px">
          {{ lockedBatch ? "标记写路径：锁定" : "标记写路径：开放" }}
        </span>
      </div>
      <div class="err" v-if="err">{{ err }}</div>
    </div>
    <div class="panel">
      <h3>标记价</h3>
      <table>
        <thead><tr><th>标的</th><th>标记</th><th>指数</th><th>基差(bps)</th><th>状态</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.instrument_id">
            <td>{{ r.symbol || r.instrument_id }}</td><td>{{ r.mark }}</td><td>{{ r.index_price }}</td>
            <td>{{ r.basis_bps }}</td>
            <td><span class="tag" :class="r.status==='live'?'ok':'warn'">{{ r.status }}</span></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel">
      <h3>盯市未实现</h3>
      <table>
        <thead><tr><th>簿</th><th>标的</th><th>仓位</th><th>均价</th><th>标记</th><th>UPNL</th></tr></thead>
        <tbody>
          <tr v-for="(r,i) in mtm" :key="i">
            <td>{{ r.sleeve_id }}</td><td>{{ r.instrument_id }}</td><td>{{ r.qty }}</td>
            <td>{{ r.avg_entry }}</td><td>{{ r.mark }}</td><td>{{ r.upnl }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`
};
