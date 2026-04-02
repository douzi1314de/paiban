from datetime import date

DAYS_CN = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']


def _past_counts(past_weeks: list) -> dict:
    """把过去几周的 {emp_id: day_count} 列表合计成 {emp_id: total}"""
    totals = {}
    for week in past_weeks:
        for eid, cnt in week.items():
            totals[eid] = totals.get(eid, 0) + cnt
    return totals


def generate_schedule(employees: list, requests: dict, past_weeks: list) -> dict:
    """
    6人7天轮班，一人上两天。

    Args:
        employees  : [{'id': int, 'name': str}]
        requests   : {emp_id: {'days_off': [0-6], 'notes': str}}
        past_weeks : [{emp_id: day_count}, ...]  最近N周

    Returns:
        {
            'assignment'       : {0-6: emp_id | None},
            'two_day_person_id': emp_id | None,
            'conflicts'        : [{'day': int|None, 'type': str, 'message': str}],
            'suggestions'      : [str],
            'fairness'         : {emp_id: {'past': int, 'this_week': int}},
        }
    """
    emp_ids = [e['id'] for e in employees]
    by_id   = {e['id']: e for e in employees}
    past    = _past_counts(past_weeks)
    for eid in emp_ids:
        past.setdefault(eid, 0)

    unavail  = {eid: set(requests.get(eid, {}).get('days_off', [])) for eid in emp_ids}
    can_work = {eid: [d for d in range(7) if d not in unavail[eid]] for eid in emp_ids}

    conflicts   = []
    suggestions = []

    # ── 检查：哪些天没人可用 ─────────────────────────────
    for d in range(7):
        if not [eid for eid in emp_ids if d in can_work[eid]]:
            conflicts.append({
                'day': d, 'type': 'no_one',
                'message': f'{DAYS_CN[d]}：全员请假，无法安排任何人'
            })

    # ── 决定谁上两天：过去工作最少且有≥2天空余 ────────────
    sorted_by_past = sorted(emp_ids, key=lambda eid: (past[eid], eid))
    two_day = None
    for eid in sorted_by_past:
        if len(can_work[eid]) >= 2:
            two_day = eid
            break
    if two_day is None:
        # 退而求其次：至少有1天空余
        for eid in sorted_by_past:
            if can_work[eid]:
                two_day = eid
                break
        if two_day:
            conflicts.append({
                'day': None, 'type': 'two_day_constrained',
                'message': (f'{by_id[two_day]["name"]} 空余天数不足两天，'
                            '两天值班安排受限，请协调')
            })

    if two_day:
        n = len(past_weeks)
        suggestions.append(
            f'建议 {by_id[two_day]["name"]} 本周上两天班'
            f'（近{n}周共上班 {past[two_day]} 天，最少）'
        )

    # ── 贪心排班（先排最难安排的天）────────────────────────
    remaining  = {eid: (2 if eid == two_day else 1) for eid in emp_ids}
    assignment = {}

    day_order = sorted(
        range(7),
        key=lambda d: len([eid for eid in emp_ids if d in can_work[eid]])
    )

    for d in day_order:
        cands = [eid for eid in emp_ids
                 if d in can_work[eid] and remaining[eid] > 0]

        if not cands:
            cands = [eid for eid in emp_ids if d in can_work[eid]]
            if cands:
                cands.sort(key=lambda eid: (
                    sum(1 for v in assignment.values() if v == eid),
                    past[eid]
                ))
                chosen = cands[0]
                assignment[d] = chosen
                conflicts.append({
                    'day': d, 'type': 'extra_shift',
                    'message': (f'{DAYS_CN[d]}：{by_id[chosen]["name"]} '
                                '被安排额外一天（人手不足所致）')
                })
            else:
                assignment[d] = None
        else:
            cands.sort(key=lambda eid: (
                sum(1 for v in assignment.values() if v == eid),
                past[eid]
            ))
            chosen = cands[0]
            assignment[d] = chosen
            remaining[chosen] -= 1

    # ── 公平统计 ─────────────────────────────────────────
    this_week = {}
    for d, eid in assignment.items():
        if eid:
            this_week[eid] = this_week.get(eid, 0) + 1

    fairness = {
        eid: {'past': past[eid], 'this_week': this_week.get(eid, 0)}
        for eid in emp_ids
    }

    totals = [fairness[eid]['past'] + fairness[eid]['this_week'] for eid in emp_ids]
    if totals and max(totals) - min(totals) >= 5:
        suggestions.append(
            '提示：近期工作天数差距已达 5 天以上，'
            '建议未来几周适当调整以均衡大家的负担'
        )

    return {
        'assignment'        : assignment,
        'two_day_person_id' : two_day,
        'conflicts'         : conflicts,
        'suggestions'       : suggestions,
        'fairness'          : fairness,
    }
