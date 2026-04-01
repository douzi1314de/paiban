from datetime import date


ROLES = ['策划', '采访', '数据', '制作', '开会']


def generate_schedule(week_start: date, employees: list, requests: dict, config: dict) -> list:
    """
    生成一周排班。

    week_start: 周一的日期
    employees: [{'id':..., 'name':..., 'roles':[...]}]
    requests: {employee_id: {'days_off':[0-6], 'preferred_role':..., 'notes':...}}
    config: {'people_per_morning':2, 'people_per_afternoon':2, 'people_per_weekend':1, 'min_planning_per_day':1}

    返回: [{'day':0-6, 'shift_type':'morning'|'afternoon'|'fullday', 'employee_id':..., 'role':...}]
    """
    ppm = config.get('people_per_morning', 2)
    ppa = config.get('people_per_afternoon', 2)
    ppw = config.get('people_per_weekend', 1)
    min_planning = config.get('min_planning_per_day', 1)

    entries = []
    # employee_id -> [(day, shift_type), ...]
    assignments = {emp['id']: [] for emp in employees}

    def days_worked(eid):
        return len(set(a[0] for a in assignments[eid]))

    def has_conflict(eid, day, shift_type):
        """晚班不能接早班：前一天晚班 -> 今天早班 不允许"""
        if shift_type == 'morning' and day > 0:
            return any(a[0] == day - 1 and a[1] == 'afternoon' for a in assignments[eid])
        return False

    def already_on(eid, day, shift_type):
        return any(a[0] == day and a[1] == shift_type for a in assignments[eid])

    def is_available(eid, day, shift_type):
        req = requests.get(eid, {})
        if day in req.get('days_off', []):
            return False
        if already_on(eid, day, shift_type):
            return False
        if days_worked(eid) >= 5:
            return False
        if has_conflict(eid, day, shift_type):
            return False
        return True

    def get_eligible(day, shift_type, required_role=None):
        result = []
        for emp in employees:
            if not is_available(emp['id'], day, shift_type):
                continue
            if required_role and required_role not in emp['roles']:
                continue
            result.append(emp)
        # 优先排少的人，其次匹配首选岗位
        result.sort(key=lambda e: (
            days_worked(e['id']),
            0 if requests.get(e['id'], {}).get('preferred_role') in e['roles'] else 1
        ))
        return result

    def pick_role(emp, preferred=None):
        if preferred and preferred in emp['roles']:
            return preferred
        return emp['roles'][0] if emp['roles'] else '其他'

    def assign(day, shift_type, emp, role):
        entries.append({'day': day, 'shift_type': shift_type, 'employee_id': emp['id'], 'role': role})
        assignments[emp['id']].append((day, shift_type))

    # 工作日（周一=0 到 周五=4）
    for day in range(5):
        for shift_type, count in [('morning', ppm), ('afternoon', ppa)]:
            assigned_ids = set()

            # 优先保证策划岗位
            if min_planning > 0:
                planners = get_eligible(day, shift_type, '策划')
                for planner in planners[:min_planning]:
                    if len(assigned_ids) >= count:
                        break
                    preferred = requests.get(planner['id'], {}).get('preferred_role')
                    assign(day, shift_type, planner, '策划')
                    assigned_ids.add(planner['id'])

            # 补充其余名额
            eligible = [e for e in get_eligible(day, shift_type) if e['id'] not in assigned_ids]
            for emp in eligible[:count - len(assigned_ids)]:
                preferred = requests.get(emp['id'], {}).get('preferred_role')
                assign(day, shift_type, emp, pick_role(emp, preferred))
                assigned_ids.add(emp['id'])

    # 周末（周六=5，周日=6）
    for day in [5, 6]:
        eligible = get_eligible(day, 'fullday')
        for emp in eligible[:ppw]:
            preferred = requests.get(emp['id'], {}).get('preferred_role')
            assign(day, 'fullday', emp, pick_role(emp, preferred))

    return entries
