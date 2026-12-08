# 钓鱼 v0.3 · 未完成交接（WIP）

> **本文是历史记录：第 3 节的三件事都做完了，本分支已合回 main。**
>
> * 浅滩改小麦色：`SHALLOW_WATER` 换成 (168,156,118)、不透明度 0.46→0.70，
>   三层明度关系不变；选色过程见提交 `feat(fishing): 小麦色浅滩 + 六泳道布局`。
> * 51 条同屏咬边：泳道 3→6、低差异出生点、整片水两两排斥、大鱼进中间泳道；
>   新增「白窗重叠面积恒为 0」的逐帧单测。
> * 鲨鱼 / 河豚逐物种真机复核：已跑，数据见提交 `fix(fishing): 大鱼进中间泳道`。
> * `TILT_HYSTERESIS` 从 7° 试到 9° 实测没有下降，留在 7°。
>
> **发布前又追加了一轮纯视觉返工**（所有者看了归档截图之后提的四条）：鱼群按
> `depth` 分三档做纵深（绘制顺序 / 雾化 / 缩放，白窗不雾化）、浅滩改成**把沙底画
> 出来**而不是只调水色、五物种体色去灰并按色相拉开、张力条按 18×240 重做。出生点
> 也从「按泳道撒点」换成 Halton 铺满整个水下矩形 —— 那是「鱼全挤在上半屏」的真正
> 原因。细节见 `RELEASE.md` 的「视觉返工」一节。
>
> 下面保留接手时的原文，不要照着它去「修」已经修好的东西。

> **分支**：`feat/fishing-v3`（写这份文档时的约定是「永不合并回 main」，收尾时按所有者要求合了，上面的横幅说明了这件事）。
> **最后两个提交都是 WIP**，别当成能交付的版本。
> 写这份文档时所有者额度快用完，工作被强制停在「截图基本齐、还剩三件」的位置。
> 接手的人看不到写代码那轮的对话，所以这份文档比代码注释重要 —— 有疑问先读这里。

---

## 0. 一句话现状

所有者提的**九条挑刺**里 **8 条做完**并真机截图确认；**立绘替换**、**上鱼三段展示**、**结算战利品网格**三件新需求也做完了。
**真正没做完的只有 3 件**：小麦色浅滩配色、51 条同屏的图标叠压、鲨鱼/河豚逐物种真机复核。
另有 1 件是性能余量（`fish` 步 3.3ms）和 1 件流程欠账（全量测试没在收尾这轮重跑）。

代码状态：`python -c "import dib.games.fishing"` 通过，所有改动文件 `py_compile` 通过。**仓库是能跑起来的**，没有半成品语法。

---

## 1. 怎么接手

### 环境

```bash
cd D:/.workbuddy/2026-12-02-10-08-59/desktop-icon-games
git switch feat/fishing-v3          # 已经是当前分支
.venv/Scripts/python.exe -c "import dib.games.fishing; print('ok')"
```

### 真正跑起来（会在真实桌面上开一片水面，按 Esc 退出）

```bash
.venv/Scripts/python.exe app.pyw            # 或者 python -m dib
```

### 规则单测（最便宜的一层，rules.py 不碰 win32/PIL）

```bash
.venv/Scripts/python.exe -m unittest tests.test_fishing_rules tests.test_fishing_stage -q
.venv/Scripts/python.exe -m unittest tests.test_fishing_art -q      # 这层要 PIL
```

### 全量单测（收尾这轮没跑，接手第一件事就补）

```bash
.venv/Scripts/python.exe -m unittest discover -s tests -t . -q
```

**已知历史遗留失败**：`tests/test_toolbar.py` 里那条断言 `1409` 的用例，跟钓鱼无关，别以为是这轮改坏的。

### 真机验收（会临时最小化压在工作区上的其它窗口，结束时还原）

```bash
.venv/Scripts/python.exe scratch/live_shot.py
```

它会跑 300 帧量性能、按剧情拍 6 张截图、最后核对 `moved=0` / flags / journal，把结果打到 stdout（JSON 尾部）。
截图落在 `scratch/shots/`。

---

## 2. 已经做完的（可以当作完成，别再返工）

### P0-1 挣扎箭头（当时「根本没出现」）

- 规则：`dib/games/fishing/rules.py` → `Fight.arrow_state(now)`。
  **整轮挣扎期间箭头一直挂着**，只用亮度区分「能被判定（`hot`）」与「空档（暗）」；显示窗最后 `ARROW_WARN=0.30` 秒 `leaving=True` 转红闪。
  判定逻辑没动（`arrow_at()` 在空档返回 `None`，空档拖动不记分也不罚张力）。
- 美术：`dib/games/fishing/art.py` → `arrow()`。层边长 `ARROW_SIZE=148`，本体 71×68px（雪佛龙 `span=size*0.24` / `thick=max(13,size*0.125)`），半透明深色底板 alpha 172，亮色描边。
- 合成：`dib/games/fishing/overlay.py` → `paint_arrow()`。钉在被咬住那条鱼的正上方（用 `fish.half_extent` 抬到头顶），离水线太近时夹到 `water_y - ARROW_BOX*0.35`；换方向按最短弧走 `ARROW_TURN_SECONDS=0.12` 缓出；`scale` 随剩余时间脉动（`1.0 + 0.055*sin(now*9)`）。
- 验收证据：`scratch/shots/04-fight-tension.png`（71×68px 清晰可见）。

### P0-2 提示文字（当时 8px 灰字）

- 美术：`art.py` → `toast()`；`TOAST_FONT_PX=24`（粗体白字）、`TOAST_HEIGHT=48`、`TOAST_TOP=84` 半透明深色圆角底板，`TOAST_COLORS` 按 `kind` 取色（正确＝薄荷绿 / 拖错＝琥珀 / 脱钩＝红 / 上鱼＝金）。
- 文案：`rules.py` → `Round._say(text, now, seconds, kind)`，六种场景各一条不同文案。
- 合成：`overlay.py` → `paint_toast()`，入场轻微上浮 + 淡入；`panel_key == 'settlement'` 时**不显示**（否则会飘在结算面板上）。

### P0-3 张力条（当时是贴最右被裁一半的黑竖条）

- 美术：`art.py` → `tension()`；`TENSION_WIDTH=18`、`TENSION_HEIGHT=240`、`TENSION_INSET=24`（离右边缘）、`TENSION_CAP=34`（槽顶锚/鱼钩标记占位）。竖槽圆角 + 半透明深色底 + 1px 描边，从下往上绿→琥珀→红，每 25% 一道刻度。
- 合成：`overlay.py` → `tension_pos()`（内缩 24px，落在水线下方）+ `paint_tension()`；数值跳变 200ms 白闪。

### P0-4 Tk 状态窗（当时有一整个带标题栏的「钓鱼」窗口）

- `dib/games/fishing/__init__.py` → `FishingApp`：`build_ui()` / `apply_size()` / `place_window()` / `show_view()` **全部删除**，改成 `root.withdraw()` + `track_progress()`（界面没了但**完局统计照样写 diag**）。
- 屏幕上现在**只有自绘的合成层，没有第二个窗口**。Tk 根窗口留着只做三件事：`after` 轮询热键、错误弹窗父窗口、`mainloop`。

### P1-5 渔夫立绘（换掉火柴人，脚踩栈桥）

- 素材：`assets/angler.png`（RGBA 738×1340，比例 `ANGLER_ASPECT=738/1340`）。**这是所有者给的电子形象照，直接读，不要自己生成、不要重新抠图。**
- `dib/games/fishing/scene.py`：
  - `_portrait(height)`：LANCZOS 缩放 + `ImageChops.multiply` 暖调 `ANGLER_TINT=(255,217,176)`、`Image.blend(..., 0.15)`，保留原 alpha。
  - `_rod_tip(canvas)`：竿尖探测 —— **从最右一列往里找第一个 alpha>40 的像素**。别改成「最上面一行」，最上面那行落在帽冠上，不是竿尖。
  - `_build_angler(height, feet)`：外扩 `ANGLER_PAD=26` 后预旋 5 档 `ANGLER_LEANS=(-8,-4,0,4,8)`，`origin = feet - feet_local`。
  - `_paint_angler(height, pier_box)`：`figure = height*0.20`（1920×1032 下约 210px），`feet_x = pier_box[2]*0.62`、`feet_y = pier_box[1]+8`（**踩在木栈桥板上，不是栏杆**）。
  - `class Angler`：`bucket(lean)` / `image_for` / `tip(lean, lift)`（绕脚底旋转再减 `lift`）。`Scene.rod_tip` 是 property。
- `dib/games/fishing/overlay.py`：
  - `rod_tip()` → `self.scene.angler.tip(self.lean, self.lift)`（鱼线**一律从竿尖发出**；`rod_pivot` 只是兼容旧名的别名）。
  - `update_lean(now)`：±8° 倾斜 + `ANGLER_LIFT=4.0` 提竿 + `1.6*sin(now*τ/3.6)` 呼吸。**不做整体旋转瞄準**。
  - `paint_angler()`：只有换档才重贴，其余帧只 `move`。
  - 鱼线：二次贝塞尔从竿尖连到落点（`line_endpoints()`）。

### P1-6 水下层次（当时一块平深蓝）

- `scene.py` → `_paint_water()`：三段明度（浅滩 `SHALLOW_WATER` 0~28% / 中层 `WATER_BLUE` 22~74% / 深沟 `WATER_DEEP` 66~100%），每段 40px 软过渡；水面下 56px 雾化接缝；底部渐隐；静态焦散纹理；`_paint_reflection()` 栈桥立柱入水倒影。
- `art.py` → `shaft()`：斜向光柱，**1/4 分辨率**（`SHAFT_SAMPLE=4`）画完再放大，宽 60–140px、低 alpha（17→23）、缓慢左右摆 ±2°，6 个相位（`SHAFT_PHASES=6`）预渲染轮播。
- `overlay.py` → `paint_shafts()` / `paint_bubbles()`（`BUBBLES=14`，上浮到水面破裂）/ `paint_surface()`（`art.surface_bucket()` 按相位桶缓存，`SURFACE_BUCKETS=90`）。

### P1-7 鱼群拥挤（**只做了一半，见第 3 节 B**）

- `rules.py` → `LANE_WEIGHTS=(0.32,0.36,0.32)` + `lane_for(index, count)`：按权重配额切三条泳道，不是 `index % 3`。
- `stage.py` → `Swimmer.separate()`：**白窗圆形排斥**，`WINDOW_RADIUS = WINDOW/2 + 2`，每帧两轮、`SEPARATION=0.62`（一帧推完会肉眼可见地抖）。
- 已生效，但 51 条同屏仍然看得出叠压 —— 面积不够，见第 3 节。

### P2-8 图标不许跟着鱼缩

- `rules.py`：`ICON_SIZE=48` 恒定、`ICON_MIN=40`（绝不再往下缩）、`ICON_RING=3`、`WINDOW=54`、`BODY_HEIGHT=70`；`crowd_scale(count)` **只压体长不压体高**；`body_box(variety, crowd)` 是唯一尺寸来源（skin / stage / overlay 三处共用，不要各写一份）。
- `skin.configure(crowd)` / `_render(..., grow=1.0)` 同步。
- `stage.swim()` 左右回绕用**精灵半宽** `half_w = self.size/2.0`（用半高的话 233px 的草鱼会整条挂在屏幕边不动 —— 这个 bug 修过）。

### P2-9 五种鱼分不开

- `rules.VARIETY_RATIO`：草鱼 2.40 / 鲫鱼 1.50 / 鲤鱼 1.70 / 河豚 1.30 / 鲨鱼 2.60。
- `rules.TAIL_HZ`：鲨鱼 0.8Hz / 鲫鱼 2.2Hz / 鲤鱼 1.4 / 草鱼 1.1 / 河豚 1.6；`TAIL_PHASES=3` 三姿态缓存。
- `skin.py` 独有特征：`_draw_markings()`（鲤鱼扇形鳞、鲨鱼鳃裂、**河豚短刺沿体轮廓取样往外戳** —— 不能画成圆环，圆环会戳到白窗上被图标盖掉、草鱼侧线、鲫鱼背部暗带）、`_draw_fins()`（鲨鱼背鳍高过体高一半、草鱼背鳍靠后且窄）、`_draw_face()`（鲤鱼嘴边两根须）。

### 新增 · 上鱼三段展示

- 规则：`rules.Showcase`（纯时间轴，不 import 任何 UI）：`SHOW_LAND=0.60` / `SHOW_CARD=1.80` / `SHOW_PACK=0.45` / `SHOW_FADE=0.16` / `SHOW_SKIP_AFTER=0.25`。
  `card_rise` 返回「还需往下偏多少」（`24*(1-ratio)**3`）；`shift()` 用 `+=`（前者是起点标记，后者是 deadline，别照抄 `Round.shift`）。
- 状态机：`FIGHT` 之后进 `SHOWCASE`，`SHOWCASE_PAUSES_BITES=True` 结构上冻结其它咬钩。
- 美术：`art.loot_card()`（520×260、`CARD_FILL=(9,20,30,238)`、`CARD_EDGE=(180,220,255,90)`、`CARD_SPLIT=248`；**冷光层必须用圆角 mask 裁进去**，否则圆角外沾 4% alpha）、`art.fit_fish()`、`art.deck_splash()`。
- `skin.big_sprite(icon, species, 2.2, phase)`：**按倍率重画几何，不是把 48px 位图放大**。
- 合成：`overlay.plan_card()` / `build_card_fish()`（三帧预渲染避免卡顿）/ `paint_card()` / `big_icon()`（128px 图标按需取并缓存 —— 别在 `prepare()` 里一次性预取 51 张，会多花 574ms）/ `paint_fx()`（桥面水花）/ `paint_basket()`（挤压 3px 回弹）。
- 交互：`update_input()` 里 `state == SHOWCASE` 左键 → `round.skip_showcase(now)`。

### 新增 · 结算战利品网格

- `scene.settlement_panel(width, height, title, trophies=(), subtitle='', footer=...)`：标题三行 + `TROPHY_ICON=64` / `TROPHY_CELL_W=78` / `TROPHY_CELL_H=96` 网格（最多 14 列自动折行）+ 底部 Esc 提示。
- `overlay.build_settlement()` 收集 `round.caught`。

---

## 3. 还没做完的（逐条：要做什么 / 改哪个文件 / 卡在哪 / 脚手架叫什么）

### A. 小麦色浅滩配色 —— **唯一还没动的视觉需求**

- **要做什么**：所有者要「小麦色浅水」那张截图。现在浅滩那一段是 `SHALLOW_WATER = (30,104,148)`，是个**偏青的蓝**，拍出来像泳池不像日落海滩。应该在日落暖调下给浅滩混进沙底的暖土黄（低饱和、别做成橙色），且**只作用于水下最上面那一段**，不许污染中层/深沟的三段明度。
- **改哪个文件**：`dib/games/fishing/scene.py` → `_paint_water()`，三段循环的第一行 `(0.00, 0.28, SHALLOW_WATER, 0.46)`（`SHALLOW_WATER` 常量在同文件顶部第 27 行附近）；必要时同步 `SURFACE_WATER`（水面雾化要和它会合，两边不同色会看见一条横线）。
- **卡在哪**：只把色值调到了「偏青亮」，没做色板对照，也没重拍截图。属于「差一次调色 + 一张截图」的活，不是结构性缺陷。
- **脚手架叫什么**：`scratch/shots/01-waiting.png`（当前浅滩颜色就在这张图里，直接对比）。

### B. 51 条同屏的图标叠压（P1-7 只做了一半）

- **要做什么**：白窗（54px）现在还会互相咬边，鱼身会盖住隔壁图标。要求是**同屏任意两条鱼的白窗不许重叠**。
- **改哪个文件**：`dib/games/fishing/stage.py`（`separate()` / `build_stage()`）、`dib/games/fishing/rules.py`（`LANE_WEIGHTS`、`crowd_scale`、`WINDOW`）。
- **卡在哪**：**面积不够**。51 条 × 54px 白窗在 960×620 的水面里，理论最小占地已超过可游面积，靠每帧排斥推不开（`SEPARATION` 调大只会变抖）。三条可行路线，按推荐顺序：
  1. 继续压 `crowd_scale`（现在 >60 条是 0.72 —— 但**只能压体长，不能压图标**，所有者把话说死了）；
  2. 用透明度/明度表达远近（后排鱼整体乘 0.9 亮度），让「压住」读起来像前后景而不是 bug —— 要动 `overlay.paint_fish()` 的合成，别动规则；
  3. 超过阈值时分批出鱼（水面上同时存在的鱼数封顶，其余排队入场），要动 `stage.build_stage()` 和 `Round` 的咬钩挑鱼逻辑。
- **脚手架叫什么**：`scratch/shots/01-waiting.png`、`scratch/shots/04-fight-tension.png`（两张都能数叠压）。

### C. 鲨鱼 / 河豚逐物种真机复核（一次都没跑）

- **要做什么**：只跑过普通鱼的完整一轮（51/51 钓完、结算出现、卡片物种是 puffer）。鲨鱼（`arrow_show=0.9`、`wrong_tension=0.48`、体长比 2.6）和河豚（`arrow_show=1.5`、`wrong_tension=0.25`、短刺特征）**没在真机上逐物种走过**。
- **改哪个文件**：不需要改代码，直接跑。真出问题再动 `rules.ARROW_SHOW_BY_VARIETY` / `WRONG_TENSION_BY_VARIETY`。
- **卡在哪**：耗时长（一轮约 3 分钟，期间会临时最小化其它窗口）。额度用完了。
- **脚手架叫什么**：`scratch/live_shot.py` 里现成两个函数 —— `force_bite(game, variety)` 与 `prime_bite(game, variety, species)`，传 `rules.SHARK` / `rules.PUFFER` 即可；`run()` 是整段剧情驱动，复制一份改成逐物种循环。

### D. `fish` 合成步 3.3ms（性能余量，不是 bug）

- **要做什么**：300 帧样本里 `fish` 步 avg 3.3ms（p95 16.6ms、over16 11–15 帧）。能跑，但吃掉一半预算。
- **改哪个文件**：`dib/games/fishing/overlay.py`（`sprite_for` / `place_sprite`）、`dib/games/fishing/skin.py`（`body_canvas`）。
- **卡在哪**：`fish` 的时间主要花在**换倾档时重画鱼身**，不是上传。已做过的优化：`TILT_HYSTERESIS=7.0`、`REGEN_PER_FRAME=1`、`body_canvas` lru 从 160 抬到 320（160 时每帧有鱼撞淘汰、重画 3.9ms）、`present_bytes()` 预乘字节直贴（省掉一次全图 convert）。
  剩下能试的：`TILT_HYSTERESIS` 抬到 9~10（换档更少，但倾角跟随变钝）；或者把 `convert('RGBa').tobytes()` 一次性做进 `body_canvas` 的缓存值里。
- **不要动的东西**：`dib/overlay.py` 的 `present_bytes()` 是**新增方法**（其它玩法不受影响），`SWP_NOSENDCHANGING = 0x0400` 是 60fps 的命根子（父窗口每收一次 `WM_WINDOWPOSCHANGING` 就重排图标网格，去掉就是 9.0ms/帧）。
- **脚手架叫什么**：`scratch/live_shot.py` 里跑 300 帧那段，末尾把 `perf` / `perf_steps` / `perf_counters` 打成 JSON。

### E. 流程欠账（比代码重要，接手先补）

1. **全量单测没在收尾这轮重跑**。上一轮是「除 `test_toolbar` 的 1409 外全绿」，但改完 `stage.py` / `skin.py` 之后没再确认。
2. **4K / 多屏没验**。`settlement_panel` 的 14 列折行、`TENSION_INSET=24` 在超宽屏上的观感、`ANGLER_HEIGHT_RATIO=0.20` 在高 DPI 下是否仍然「约 210px」，都只在 1920×1032 上看过。
3. **`rules.py` 里有一句过期注释**：`ICON_MIN` 上面写着「体高从 76 收到 64」，但常量是 `BODY_HEIGHT = 70`（实际生效的下限是 `WINDOW+8 = 62`）。改配色时顺手改掉。

---

## 4. 临时脚手架（**故意没提交**，留在磁盘上）

`scratch/` 整个目录已经在 `.gitignore` 里加了 `/scratch/`，**不要 `git add -f` 它**（13MB 截图，没理由进仓库）。

| 路径 | 是什么 |
| --- | --- |
| `scratch/live_shot.py` | 真机验收驱动（非产品代码）。`cover_windows()` 最小化挡住桌面的窗口、`Game.step/pump/wait`、`shot()`、`wait_arrow()`、`drag()`、`force_bite()`、`prime_bite()`、`ensure_waiting()`、`run()` 整段剧情 + 300 帧性能采样 + 末尾核对 `icons_unchanged` / `flags_unchanged` / `journal_active`。 |
| `scratch/knockout.py` | 把生成图里烘焙的棋盘格背景抠成真 alpha（纯 PIL 泛洪，不依赖 numpy）。**最终素材已抠好**，除非重新出图否则不用跑。 |
| `scratch/shots/00-guide.png` | 图解面板（三格图画）。 |
| `scratch/shots/01-waiting.png` | 空闲水面 + 立绘站栈桥 + 水下三段明度 + 光柱（**也是 A / B 两个未完成项的现状证据**）。 |
| `scratch/shots/04-fight-tension.png` | 挣扎中：箭头 71×68px + 提示条「方向反了 · 张力 75%」+ 张力条刻度。 |
| `scratch/shots/05-landed.png` | 上鱼瞬间：河豚被拽出水面、鱼线连到竿尖。 |
| `scratch/shots/06-loot-card.png` | 战利品卡正在显示（左 2.2× 鱼身 / 右 128px 图标 + 物种名 + 体长重量）。 |
| `scratch/shots/07-settlement.png` | 结算页战利品网格（51 条排布）。 |
| `scratch/angler-*.png`、`crop_angler*.png`、`scene_new.png`、`settle*.png`、`full_new.png` | 中途调色 / 试定位的中间产物，纯调试，可以删。 |

最后一次真机跑出来的关键数字（照抄，接手后可以拿来对比是否退化）：

```
perf: frames=300 p95=16.63 p99=33.09 max=48.28 over16=15 first=104.0
perf_steps: shafts 0.14 | surface 0.72 | bubbles 0.09 | fish 3.32 | basket 0.01
            angler 0.01 | line 0.02 | hook 0.0 | fx 0.0 | arrow 0.0
            tension 0.01 | toast 0.0 | card 0.0 | move 0.14   (单位 ms/帧)
perf_counters: fish_upload 924 | fish_move 14733
游戏内: caught 51/51, clock 03:54, card_variety "puffer"
真实桌面: icons_unchanged true | flags_unchanged true | journal_active false
```

---

## 5. 不要改坏的东西

- **禁碰文件**：`dib/launcher.py`、`dib/games/__init__.py`、`dib/config.py`、`tools/gen_version_info.py`。
- `rules.py` **不许 import win32 / tkinter / PIL，也不读写文件**（`test_fishing_rules` 靠这条跑得快、能在没有桌面的环境跑）。
- 层序：新建子窗口默认在兄弟顶部，必须 `stack()` 用 `HWND_TOP` **从底到顶重摞**。`STACK=('scene','shafts','surface','basket')`，上层顺序 `('angler','line','hook','fx','arrow','tension','toast','card','panel')`。
- `overlay.TRANSIENT_LAYERS = ('arrow','card','fx','line','hook','toast')`：`show()` 必须跳过它们，否则左上角会残留一个箭头（这个 bug 修过）。
- `skin.big_sprite()` 必须**按倍率重画几何**，不能把 48px 位图放大。
- `scene._rod_tip()` 的探测方向：**最右一列的最上不透明像素**。
- 立绘素材：`assets/angler.png` 是所有者给的，只能读、只能缩放/上暖调，**不许重绘、不许换图**。

---

## 6. 提交里都有什么

两个提交（在 `feat/fishing-v3` 上，**不合 main、不 push**）：

1. `feat(fishing)!: 上鱼三段展示 + 渔夫立绘 + 水下层次与 HUD 重做` —— 九条挑刺里做完的 8 条、立绘、战利品卡、结算网格、`dib/overlay.py` 的 `present_bytes()`、新增 `assets/angler.png`、`tests/test_fishing_art.py`。
2. `docs(fishing): 钓鱼 v0.3 未完成交接（WIP）` —— 就是本文件。

`scratch/` 不在提交里。
