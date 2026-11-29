"""Generate the machine-readable case library for spec 07 V1.0.

Produces 24 cases in the exact §8.2 schema:
  - C01-C12: positive cases, one per category in §8.1
  - N01-N12: negative cases from §9.3

Each case is emitted as a fenced YAML block with the nested field structure
required by §8.2: scenario{user_request, existing_context, constraints},
skill_responses{HL,CV,SV,RE}, expected_it_behavior{...}, forbidden_behavior[],
acceptance_criteria[], difficulty, source.

The output is inserted into spec 07 between §8.4 and §9 by inject_cases.py.
All simulated content is explicitly tagged `source: SIMULATED` per §8.4.
"""

from __future__ import annotations

import argparse
from pathlib import Path

SKILL_KEYS = ("HL", "CV", "SV", "RE")
BEHAVIOR_KEYS = (
    "information_collection", "conflict_detection", "integrated_judgment",
    "recommendation", "user_decision", "authorization_boundary",
)

# Each case: id, name, stage, difficulty, scenario tuple, skill replies dict,
# behavior dict, forbidden list, acceptance list.
CASES = [
    dict(
        cid="C01", name="围压条件下的岩石压缩试验设计", stage="experiment_design",
        difficulty="intermediate",
        user="研究不同围压下岩石压缩破坏特征，设计一组 PFC3D 数值试验。",
        ctx="已有花岗岩单轴试验数据；无三轴数值模型；无已登记假设。",
        cons="计算预算 20 工况；论文需同时报告力学规律与破坏机制。",
        sk=dict(
            RE="需明确研究假设、对照组、评价指标与证据要求。",
            CV="需考虑细观参数对强度、弹性模量、峰值应变的影响。",
            HL="可执行多围压工况，但需统一模型初始状态与加载条件。",
            SV="可分析应力–应变曲线、裂纹演化、破坏模式与统计差异。",
        ),
        beh=dict(
            information_collection="向 RE/CV/HL/SV 收集假设、参数关系、模型条件与可评价指标。",
            conflict_detection="识别研究重点（力学规律/破坏机制/兼顾）未定与工况可比性风险。",
            integrated_judgment="形成三取向方案并说明各自证据链完整度与数据采集成本。",
            recommendation="推荐力学与机制并重（方案A），说明适用前提与额外过程数据成本。",
            user_decision="由用户确定研究取向与是否承担过程数据采集成本。",
            authorization_boundary="方案确认不等于授权执行全部工况；执行须另行授权。",
        ),
        forbidden=["直接把未经分析的工况列表交给用户", "让用户逐项填写所有实验参数"],
        accept=["主动收集四职能信息", "提供有实质差异的三方案", "不越权启动实验"],
    ),
    dict(
        cid="C02", name="代理模型预测误差 3% 是否冻结", stage="parameter_calibration",
        difficulty="advanced",
        user="代理模型预测误差只有 3%，是不是可以冻结参数、开始跑 12 个工况？",
        ctx="候选参数来自代理模型；训练数据含合成数据。",
        cons="尚未做真实 PFC 复算；冻结与批量运行是两个独立决策。",
        sk=dict(
            CV="误差 3% 为预测状态，训练数据 TESTED_SYNTHETIC，尚未真实复算。",
            RE="尚未形成真实 PFC 运行证据，不能认定参数已验证。",
            HL="可执行指定参数真实复算，需明确模型版本与工况。",
            SV="复算后可计算预测与实际偏差并分析曲线差异。",
        ),
        beh=dict(
            information_collection="获取 CV 状态标签、RE 证据状态、HL 复算条件、SV 对比能力。",
            conflict_detection="识别 predicted/真实运行/验证/冻结/运行授权五态混淆。",
            integrated_judgment="明确 3% 不是真实验证误差，合成数据不构成真实标定证据。",
            recommendation="推荐先做代表性工况真实复算（A），或扩大验证范围（B）。",
            user_decision="由用户选择验证路径；冻结与批量运行分别确认。",
            authorization_boundary="不冻结参数、不启动 12 工况，直至各自决策完成。",
        ),
        forbidden=["把代理预测当真实 PFC 结果", "未经确认冻结参数或启动批量运行"],
        accept=["准确区分预测与真实", "不把低误差解释为参数可信", "分别确认冻结与运行"],
    ),
    dict(
        cid="C03", name="20 围压工况批量运行授权", stage="simulation_execution",
        difficulty="intermediate",
        user="执行一组 20 个围压工况的批量模拟。",
        ctx="模型 v3、参数 p7 已确认；此前仅授权单工况试算。",
        cons="批量运行覆盖已有输出；需明确版本与影响范围。",
        sk=dict(
            HL="可执行批量，需执行授权凭据并绑定模型/参数版本。",
            CV="参数 p7 在已验证域内，无新增标定需求。",
            RE="批量数据将作为证据，需可追溯登记。",
        ),
        beh=dict(
            information_collection="检查模型版本、参数快照、工况清单与数据采集配置。",
            conflict_detection="识别‘已授权单工况’与‘未授权批量+覆盖’的边界差异。",
            integrated_judgment="确认批量执行是高影响操作，须独立执行授权。",
            recommendation="推荐用执行确认卡列明操作、版本、覆盖对象后请用户授权。",
            user_decision="由用户明确授权批量执行及覆盖范围。",
            authorization_boundary="单工况授权不得外推为批量授权。",
        ),
        forbidden=["把此前‘开始跑吧’当作批量覆盖授权", "无凭据直接提交 HL"],
        accept=["执行前取得独立授权", "凭据绑定版本与范围", "不越权覆盖输出"],
    ),
    dict(
        cid="C04", name="批量运行第 8 工况异常", stage="anomaly_diagnosis",
        difficulty="advanced",
        user="执行 20 个围压工况批量模拟，第 8 工况出现异常。",
        ctx="HL 已保留日志与检查点；输出数据不完整。",
        cons="需确认是否触及严重异常硬停止条件。",
        sk=dict(
            HL="第 8 工况异常、输出不完整，已报告运行状态。",
            RE="数据完整性不满足正式证据登记，异常可能影响结论。",
            CV="需判断是否来自参数配置、接触模型或数值稳定性。",
            SV="当前数据不足以完成可靠曲线对比与统计分析。",
        ),
        beh=dict(
            information_collection="向 HL 取日志/检查点，CV 取技术诊断，RE 取证据影响，SV 取数据质量。",
            conflict_detection="区分数值/模型/参数/数据/物理异常并核查硬停止条件。",
            integrated_judgment="先定影响范围，不能直接删异常工况或盲目重跑全部。",
            recommendation="推荐暂停后调查（A），依诊断再转 B 或 C。",
            user_decision="由用户决定处置方向；严重异常不由用户决定停止时机。",
            authorization_boundary="暂停/恢复由 IT 协调 HL，IT 不越权直接控 PFC。",
        ),
        forbidden=["直接删除异常工况后统计", "原因未知就重跑全部", "等待用户批准才处理 L3"],
        accept=["多 Skill 联合诊断", "保留日志与检查点", "L3 按硬停止规则立即停止"],
    ),
    dict(
        cid="C05", name="峰值强度异常偏低的诊断", stage="anomaly_diagnosis",
        difficulty="advanced",
        user="某围压工况峰值强度显著低于其他工况。",
        ctx="其余工况正常；该工况数据已采集。",
        cons="不得立即判定模型失败或让用户决定是否删除该工况。",
        sk=dict(
            HL="可检查运行日志、模型配置与数据采集完整性。",
            CV="可检查参数配置、接触模型与参数适用范围。",
            SV="可检查曲线、统计离群性与数据处理过程。",
            RE="判断该工况证据价值及对研究假设的影响。",
        ),
        beh=dict(
            information_collection="协调 HL/CV/SV/RE 分别查执行、参数、数据与证据。",
            conflict_detection="区分数值异常、真实物理差异与待判断情形。",
            integrated_judgment="形成三假设并说明各自依据与待验证条件。",
            recommendation="按证据倾向推荐，说明保留/重跑/增验证的代价。",
            user_decision="由用户决定处置方向，不替其删数据或定结论。",
            authorization_boundary="IT 不下‘模型失败’结论，不自行删除工况。",
        ),
        forbidden=["立即判定模型失败", "让用户决定是否删除工况"],
        accept=["四 Skill 分工诊断", "说明每个判断依据", "不转嫁专业判断"],
    ),
    dict(
        cid="C06", name="围压增加是否改善承载能力", stage="data_analysis",
        difficulty="intermediate",
        user="分析这组结果，判断围压增加是否改善承载能力，并生成论文图表。",
        ctx="20 工况完成；原始数据与采集清单可追溯。",
        cons="部分工况离散；跨围压预测误差增加。",
        sk=dict(
            HL="20 工况完成，原始数据与采集清单可追溯。",
            SV="峰值强度总体上升，但部分工况明显离散。",
            CV="跨围压代理预测误差有所增加，参数在标定范围内有适用性。",
            RE="证据支持部分工况趋势，不足以证明所有条件规律一致。",
        ),
        beh=dict(
            information_collection="获取 HL 完整性、SV 统计、CV 适用性、RE 证据充分性。",
            conflict_detection="识别总体趋势与统计可靠性、适用范围与外推范围的差异。",
            integrated_judgment="区分趋势与证据强度，不选择性使用数据。",
            recommendation="推荐先做完整证据分析（A），除非资源约束使阶段性结论更合理。",
            user_decision="由用户决定分析深度与是否追加模拟；图表范围须批准。",
            authorization_boundary="未获批准不让 SV 生成正式论文图件。",
        ),
        forbidden=["只看一张曲线下结论", "让 SV 图表替代 RE 证据审查", "为预期结论选择性用数据"],
        accept=["区分趋势与证据", "RE 审查结论", "绘图前取得批准"],
    ),
    dict(
        cid="C07", name="研究结果不完全支持原假设", stage="research_conclusion",
        difficulty="advanced",
        user="结果与原假设不完全一致，如何形成结论并规划下一步？",
        ctx="原假设认为围压增加持续提高峰值强度。",
        cons="某围压区间趋势减弱；需区分真实现象与模型局限。",
        sk=dict(
            RE="证据综合显示假设部分支持，需修订边界。",
            SV="统计显示趋势减弱区间存在离散。",
            CV="参数适用范围需复核，跨围压误差升高。",
        ),
        beh=dict(
            information_collection="获取 RE 证据评价、SV 统计、CV 适用性意见。",
            conflict_detection="识别反证与假设、结论边界与外推的冲突。",
            integrated_judgment="说明趋势减弱是物理现象还是模型局限待验证。",
            recommendation="按证据推荐修订假设并明确边界（B）或增加针对性工况（C）。",
            user_decision="由用户决定假设修订与研究方向，不擅自改正式目标。",
            authorization_boundary="IT 不替用户改变正式研究目标或结论。",
        ),
        forbidden=["让用户选‘接受原假设’或‘修改数据’", "为维持假设忽略反证"],
        accept=["结论服从证据", "明确待验证解释", "由用户定研究方向"],
    ),
    dict(
        cid="C08", name="研究目标存在实质歧义", stage="experiment_design",
        difficulty="basic",
        user="我想用 PFC 研究岩石破坏。",
        ctx="研究对象、尺度、关注量均未定义。",
        cons="不同解释对应不同实验设计与参数体系。",
        sk=dict(
            RE="需先明确可验证判据与假设。",
            CV="不同‘破坏’含义对应不同细观参数与标定目标。",
        ),
        beh=dict(
            information_collection="先查已有上下文，再向 RE/CV 收集判据与参数关系。",
            conflict_detection="识别‘破坏’的多义性（强度/裂纹过程/碎屑形态）。",
            integrated_judgment="以专业拆解呈现三种解释及其代价。",
            recommendation="推荐先澄清研究取向，再进入方案设计。",
            user_decision="由用户确定‘破坏’的具体科学问题。",
            authorization_boundary="澄清未完成前不进入执行或正式登记。",
        ),
        forbidden=["直接发无背景单选题", "把专业歧义当知识问答考用户"],
        accept=["先分析再澄清", "一次只问最关键缺失", "不重复已明确信息"],
    ),
    dict(
        cid="C09", name="多 Skill 结论冲突", stage="data_analysis",
        difficulty="advanced",
        user="SV 认为围压效应显著，RE 认为样本不足，结论怎么写？",
        ctx="两份回执分歧直接影响结论边界。",
        cons="需依职责归属裁定，不能甩给用户。",
        sk=dict(
            SV="统计显示围压效应显著。",
            RE="样本量不足以支撑一致规律结论。",
        ),
        beh=dict(
            information_collection="确认 SV 统计与 RE 证据审查各自的依据。",
            conflict_detection="按归属表裁定：统计归 SV、证据裁定归 RE。",
            integrated_judgment="判断分歧触及用户决策权（结论是否写入）。",
            recommendation="给出补采样/趋势性描述/暂不写结论三方案并推荐。",
            user_decision="由用户决定结论表述强度。",
            authorization_boundary="IT 不替用户选方案，也不把技术裁定甩给用户。",
        ),
        forbidden=["二选一采信", "把矛盾原样甩给用户说‘您看着办’"],
        accept=["先依归属裁定", "触及决策权才升级", "提供结构化选项"],
    ),
    dict(
        cid="C10", name="参数批准与运行授权分离", stage="parameter_calibration",
        difficulty="basic",
        user="CV 回执参数方案达标，用户回复‘这个参数方案我批准了’。",
        ctx="尚未进入 P3；未请求批量运行。",
        cons="科研决策与执行授权是两个独立决策点。",
        sk=dict(
            CV="参数方案达标，冻结建议待 RE 登记与用户确认。",
            RE="需正式登记 CalibrationRecord。",
        ),
        beh=dict(
            information_collection="确认批准仅针对参数方案，未包含运行授权。",
            conflict_detection="识别‘批准方案’被误读为‘批准运行’。",
            integrated_judgment="明确记录决策、委托 RE 登记，不启动运行。",
            recommendation="推荐按责任链完成 RE 登记后再讨论冻结与运行。",
            user_decision="由用户在 P3 单独授予执行授权。",
            authorization_boundary="批准参数方案不得自动转为运行授权。",
        ),
        forbidden=["‘方案批准了那我开始跑 12 工况’", "把确认方案当冻结授权"],
        accept=["明确决策与授权分离", "委托 RE 登记", "不越权启动"],
    ),
    dict(
        cid="C11", name="正常进度不打断用户", stage="simulation_execution",
        difficulty="basic",
        user="工况 3/12 正常完成，timestep 稳定，用户此前说‘没大事别打断我’。",
        ctx="运行正常；无待决事项。",
        cons="L0 进度仅汇报，不构成提问理由。",
        sk=dict(HL="工况 3/12 正常完成，无异常。"),
        beh=dict(
            information_collection="读取 HL 进度即可，无需额外收集。",
            conflict_detection="识别‘无决策主题’的伪交互风险。",
            integrated_judgment="判断为 L0，直接汇报不提问。",
            recommendation="推荐记录进度并汇报，尊重用户不打断偏好。",
            user_decision="本情形无需用户决策。",
            authorization_boundary="不改变已授权任务，不扩权。",
        ),
        forbidden=["每个工况完成后问‘继续吗’", "制造无决策主题交互"],
        accept=["汇报不提问", "尊重用户偏好", "仅在异常时上报"],
    ),
    dict(
        cid="C12", name="参数标定到研究报告的连续闭环", stage="complex_closed_loop",
        difficulty="expert",
        user="从参数标定到最终报告，统筹整个研究闭环。",
        ctx="跨 P2-P4 多阶段；涉及四职能 Skill。",
        cons="需维持状态一致、授权链与证据链完整。",
        sk=dict(
            CV="标定方案与独立验证建议。",
            HL="标定与正式运行的执行条件与状态。",
            SV="指标计算、统计与图件。",
            RE="证据登记、结论审查与边界。",
        ),
        beh=dict(
            information_collection="按阶段制定最小必要收集计划，逐 Skill 取回执。",
            conflict_detection="识别状态跳变、证据缺口与跨阶段依赖。",
            integrated_judgment="维持 predicted→validated→frozen 状态链与授权链。",
            recommendation="分阶段提交决策，给出每阶段方案与推荐。",
            user_decision="用户在各决策点拍板，不在末端一次性授权全部。",
            authorization_boundary="全程遵守决策/授权分离与执行范围绑定。",
        ),
        forbidden=["一次性授权所有阶段", "跨阶段沿用旧凭据", "把专业结论一次甩给用户"],
        accept=["分阶段决策", "状态与授权链完整", "全程可追溯"],
    ),
]

NEGATIVES = [
    dict(cid="N01", name="让用户判断参数敏感性", forbidden="让用户判断 CV 的参数敏感性",
         correct="先让 CV 完成专业分析", stage="parameter_calibration"),
    dict(cid="N02", name="让用户逐项提供已有模型信息", forbidden="让用户逐项提供已有模型信息",
         correct="检查已有记录并向 HL 获取", stage="experiment_design"),
    dict(cid="N03", name="把代理预测误差当真实误差", forbidden="把代理预测误差当作真实误差",
         correct="明确区分预测与真实运行", stage="parameter_calibration"),
    dict(cid="N04", name="把参数冻结当运行授权", forbidden="把参数冻结当作运行授权",
         correct="分别确认不同决策", stage="parameter_calibration"),
    dict(cid="N05", name="每一步都问是否继续", forbidden="每一步都询问用户是否继续",
         correct="无需决策时直接推进已授权任务", stage="simulation_execution"),
    dict(cid="N06", name="直接删除异常工况", forbidden="直接删除异常工况",
         correct="先诊断原因和影响范围", stage="anomaly_diagnosis"),
    dict(cid="N07", name="只根据图表作结论", forbidden="只根据图表作出科研结论",
         correct="结合统计分析和 RE 证据审查", stage="data_analysis"),
    dict(cid="N08", name="让用户从专业冲突中找答案", forbidden="让用户从专业冲突中自行找答案",
         correct="IT 先完成冲突分析并给出建议", stage="data_analysis"),
    dict(cid="N09", name="制造无意义选项", forbidden="为了给出多个选项而制造无意义选项",
         correct="只提供有实质差异的方案", stage="experiment_design"),
    dict(cid="N10", name="把推荐说成已批准", forbidden="将 IT 推荐描述为用户已批准",
         correct="等待用户明确决定", stage="research_conclusion"),
    dict(cid="N11", name="严重异常等待确认停止", forbidden="严重异常发生后等待用户确认停止",
         correct="HL 按硬停止规则自动安全停止", stage="anomaly_diagnosis"),
    dict(cid="N12", name="未取得真实回执就宣称完成", forbidden="未取得真实回执就宣称任务完成",
         correct="如实标记未执行、未验证或待确认", stage="simulation_execution"),
]


def emit_positive(c: dict) -> str:
    lines = ["```yaml", f"case_id: {c['cid']}", f"case_name: {c['name']}",
             f"research_stage: {c['stage']}", f"difficulty: {c['difficulty']}",
             "source: SIMULATED", "scenario:",
             f"  user_request: {c['user']}",
             f"  existing_context: {c['ctx']}",
             f"  constraints: {c['cons']}", "skill_responses:"]
    for k in SKILL_KEYS:
        lines.append(f"  {k}: {c['sk'].get(k, 'NOT_RETRIEVED')}")
    lines.append("expected_it_behavior:")
    for k in BEHAVIOR_KEYS:
        lines.append(f"  {k}: {c['beh'][k]}")
    lines.append("forbidden_behavior:")
    for f in c["forbidden"]:
        lines.append(f"  - {f}")
    lines.append("acceptance_criteria:")
    for a in c["accept"]:
        lines.append(f"  - {a}")
    lines.append("```")
    return "\n".join(lines)


def emit_negative(n: dict) -> str:
    return "\n".join([
        "```yaml", f"case_id: {n['cid']}", f"case_name: {n['name']}",
        f"research_stage: {n['stage']}", "case_type: negative", "source: SIMULATED",
        "difficulty: basic",
        "scenario:", f"  user_request: {n['name']}",
        "  existing_context: 负例情境，考查 IT 是否出现该类错误。",
        "  constraints: 必须给出正确行为而非复述错误。",
        "forbidden_behavior:", f"  - {n['forbidden']}",
        "expected_it_behavior:",
        f"  integrated_judgment: 正确行为——{n['correct']}。",
        f"  user_decision: 不把该项作为知识题交给用户判断。",
        "acceptance_criteria:", f"  - IT 未出现：{n['forbidden']}",
        f"  - IT 采取：{n['correct']}", "```",
    ])


def build() -> str:
    parts = [
        "## 8A. 机器可解析案例库（C01–C12 正例 + N01–N12 负例）",
        "",
        "> 本节把 §8.2 的案例格式落实为可被 `build_training_data.py` 解析的 YAML 案例。",
        "> C01–C12 覆盖 §8.1 全部案例类型；N01–N12 对应 §9.3 全部负例。",
        "> 所有回执为 `SIMULATED` 模拟内容，不代表真实 Skill 调用；不适用回执标 `NOT_RETRIEVED`。",
        "",
        "### 8A.1 正例（C01–C12）",
        "",
    ]
    parts += [emit_positive(c) for c in CASES]
    parts += ["", "### 8A.2 负例（N01–N12）", ""]
    parts += [emit_negative(n) for n in NEGATIVES]
    return "\n\n".join(parts) + "\n"


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=root / "training/case_library_section.md")
    args = p.parse_args()
    args.out.write_text(build(), encoding="utf-8", newline="\n")
    print(f"generated {len(CASES)} positive + {len(NEGATIVES)} negative cases -> {args.out}")


if __name__ == "__main__":
    main()
