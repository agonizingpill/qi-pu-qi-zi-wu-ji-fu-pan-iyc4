        import {workspace} from '../workspace.js';
        import {el} from '../dom.js';

        const page = {
  "title": "手次原件和实盘重放",
  "module": "棋钟与手次",
  "caption": "棋钟与手次",
  "detail": "棋钟员补抄自开赛累计秒数，相邻手读数差自动换算为差秒（首手从零点算）；缺读数的手与下一手标记待补，补读后一并恢复。",
  "path": "/plies",
  "columns": [
    {
      "name": "code",
      "label": "编号"
    },
    {
      "name": "game",
      "label": "对局"
    },
    {
      "name": "number",
      "label": "手次"
    },
    {
      "name": "clock_reading",
      "label": "累计棋钟秒"
    },
    {
      "name": "gap",
      "label": "相邻差秒"
    },
    {
      "name": "clock_pending",
      "label": "读数待补"
    },
    {
      "name": "capture_claim",
      "label": "记录提子数"
    },
    {
      "name": "replayed",
      "label": "重放提子数"
    },
    {
      "name": "repeat_move",
      "label": "重复落点"
    },
    {
      "name": "witness",
      "label": "已重放"
    },
    {
      "name": "adjudicated",
      "label": "勘误后确认"
    }
  ],
  "layout": "stack",
  "view": "table",
  "actions": [
    {
      "name": "attach_ply",
      "label": "登记棋谱手次",
      "path": "/plies/attach-ply",
      "fields": [
        {
          "name": "code",
          "label": "手次号",
          "kind": "text",
          "initial": "MV-32"
        },
        {
          "name": "game",
          "label": "对局号",
          "kind": "text",
          "initial": "G-41"
        },
        {
          "name": "number",
          "label": "手次",
          "kind": "int",
          "initial": 32
        },
        {
          "name": "clock_reading",
          "label": "累计棋钟秒（留空待补）",
          "kind": "float",
          "optional": true,
          "initial": null
        },
        {
          "name": "capture_claim",
          "label": "原件提子",
          "kind": "int",
          "initial": 4
        },
        {
          "name": "repeat_move",
          "label": "落点重复",
          "kind": "bool",
          "initial": true
        }
      ],
      "help": "登记自开赛起的累计秒数；差秒由相邻读数自动换算，首手从零算。读数未到时留空，该手与下一手待补。",
      "roles": [
        "operator",
        "reviewer"
      ],
      "success": "已写入"
    },
    {
      "name": "correct_clock",
      "label": "补抄/更正棋钟读数",
      "path": "/plies/correct-clock",
      "fields": [
        {
          "name": "code",
          "label": "手次号",
          "kind": "text",
          "initial": "MV-33"
        },
        {
          "name": "clock_reading",
          "label": "累计棋钟秒",
          "kind": "float",
          "initial": 360
        }
      ],
      "help": "晚到的棋钟记录补齐后，按最新读数重算整局差秒，缺读数涉及的两手一并恢复筛查。",
      "roles": [
        "operator",
        "reviewer"
      ],
      "success": "已更正"
    },
    {
      "name": "verify_replay",
      "label": "记录实盘重放",
      "path": "/plies/verify-replay",
      "fields": [
        {
          "name": "ply",
          "label": "手次号",
          "kind": "text",
          "initial": "MV-32"
        },
        {
          "name": "actual",
          "label": "棋盘重放提子",
          "kind": "int",
          "initial": 2
        }
      ],
      "help": "复核员逐子重放并保存实数。",
      "roles": [
        "reviewer"
      ],
      "success": "已写入"
    }
  ]
};

        export const {title} = page;
        export const key = "plies";
        export async function render(root, role) {
          await workspace(root, role, page);

        }
