#!/usr/bin/env python3
"""
Astra Gateway RPA Manager

统一管理所有消费者服务的总控服务。
支持启动、停止、重启、状态监控等功能。
"""
import sys
import os
import yaml
import signal
import subprocess
import time
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional

# 添加项目根目录到 Python 路径
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.core.database import get_db_session
from src.services.bot_service import BotService
from src.models.bot import Bot
from sqlalchemy import text

# 配置路径
CONFIG_FILE = PROJECT_ROOT / "consumers" / "consumer_config.yaml"
PID_DIR = PROJECT_ROOT / "pids"
LOG_DIR = PROJECT_ROOT / "logs"


class RPAManager:
    """RPA 总控服务"""

    def __init__(self, config_path: str = None):
        self.config_path = config_path or str(CONFIG_FILE)
        self.config = self._load_config()
        self.processes: Dict[str, subprocess.Popen] = {}

    def _load_config(self) -> dict:
        """加载配置文件"""
        if not os.path.exists(self.config_path):
            print(f"⚠️  配置文件不存在: {self.config_path}")
            return {"consumers": {}, "global": {}}

        with open(self.config_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)

    def _get_pid_file(self, consumer_name: str) -> Path:
        """获取消费者 PID 文件路径"""
        return PID_DIR / f"{consumer_name}_rpa.pid"

    def _get_log_file(self, consumer_name: str) -> Path:
        """获取消费者日志文件路径"""
        return LOG_DIR / f"{consumer_name}_rpa.log"

    def _get_consumer_bot_ids(self, consumer_name: str) -> List[str]:
        """从数据库获取消费者关联的机器人ID列表"""
        try:
            db = get_db_session()
            # 查询 consumer_bot_mappings 表
            result = db.execute(
                text("SELECT bot_id FROM consumer_bot_mappings WHERE consumer_name = :name"),
                {"name": consumer_name}
            ).fetchall()
            return [row[0] for row in result] if result else []
        except Exception as e:
            print(f"⚠️  获取机器人配置失败: {e}")
            return []

    def _is_running(self, consumer_name: str) -> bool:
        """检查消费者是否正在运行"""
        pid_file = self._get_pid_file(consumer_name)
        if not pid_file.exists():
            return False

        try:
            with open(pid_file, 'r') as f:
                pid = int(f.read().strip())
            # 检查进程是否存在
            os.kill(pid, 0)
            return True
        except (OSError, ValueError):
            return False

    def status(self) -> None:
        """显示所有消费者状态"""
        print("\n=== Astra Gateway RPA Manager ===")
        print(f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")

        # 显示机器人列表
        print("[已注册机器人]")
        try:
            db = get_db_session()
            bots = db.query(Bot).filter(Bot.status == 'active').all()
            for bot in bots:
                print(f"  • {bot.bot_id} ({bot.name})")
        except Exception as e:
            print(f"  ⚠️  无法读取机器人列表: {e}")
        print()

        # 显示消费者状态
        print("[消费者服务]")
        consumers = self.config.get("consumers", {})
        if not consumers:
            print("  ⚠️  没有配置的消费者")
            return

        for name, config in consumers.items():
            enabled = config.get("enabled", True)
            if not enabled:
                continue

            running = self._is_running(name)
            status_icon = "🟢 运行中" if running else "🔴 已停止"

            # 获取关联的机器人
            bot_ids = self._get_consumer_bot_ids(name)
            bots_str = ", ".join(bot_ids) if bot_ids else "未配置"

            display_name = config.get("name", name)
            print(f"  {name}: {status_icon}")
            print(f"      名称: {display_name}")
            print(f"      机器人: {bots_str}")
            print()

    def start(self, consumer_name: str) -> bool:
        """启动指定消费者"""
        if consumer_name not in self.config.get("consumers", {}):
            print(f"❌ 消费者不存在: {consumer_name}")
            return False

        if self._is_running(consumer_name):
            print(f"⚠️  {consumer_name} 已在运行中")
            return True

        consumer_config = self.config["consumers"][consumer_name]
        if not consumer_config.get("enabled", True):
            print(f"❌ {consumer_name} 已禁用")
            return False

        # 获取关联的机器人ID
        bot_ids = self._get_consumer_bot_ids(consumer_name)
        if not bot_ids:
            print(f"⚠️  {consumer_name} 没有关联的机器人，从数据库查询系统默认 Bot")
            # 从数据库查询系统默认 Bot，替代环境变量硬编码
            try:
                db = get_db_session()
                try:
                    svc = BotService(db)
                    default_bot = svc.get_system_default_bot()
                    bot_ids = [default_bot.bot_id] if default_bot else []
                finally:
                    db.close()
            except Exception:
                bot_ids = []

        # 启动服务
        module = consumer_config.get("module")
        start_script = PROJECT_ROOT / "consumers" / consumer_name.replace("_", "").title() / "start.sh"

        # 尝试使用启动脚本
        if start_script.exists():
            try:
                subprocess.run(["bash", str(start_script)], check=True)
                print(f"✅ {consumer_name} 启动成功 (bot_ids: {', '.join(bot_ids)})")
                return True
            except subprocess.CalledProcessError as e:
                print(f"❌ {consumer_name} 启动失败: {e}")
                return False
        else:
            print(f"⚠️  启动脚本不存在: {start_script}")
            return False

    def stop(self, consumer_name: str) -> bool:
        """停止指定消费者"""
        pid_file = self._get_pid_file(consumer_name)

        if not pid_file.exists():
            print(f"⚠️  {consumer_name} 未运行")
            return True

        try:
            with open(pid_file, 'r') as f:
                pid = int(f.read().strip())

            os.kill(pid, signal.SIGTERM)
            time.sleep(0.5)

            # 如果进程还在，强制杀死
            try:
                os.kill(pid, 0)
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

            pid_file.unlink()
            print(f"✅ {consumer_name} 已停止")
            return True
        except Exception as e:
            print(f"❌ 停止 {consumer_name} 失败: {e}")
            return False

    def restart(self, consumer_name: str) -> bool:
        """重启指定消费者"""
        print(f"🔄 重启 {consumer_name}...")
        self.stop(consumer_name)
        time.sleep(1)
        return self.start(consumer_name)

    def start_all(self) -> None:
        """启动所有启用的消费者"""
        consumers = self.config.get("consumers", {})
        started = 0

        for name in consumers:
            if consumers[name].get("enabled", True):
                if self.start(name):
                    started += 1

        print(f"\n✅ 已启动 {started}/{len(consumers)} 个消费者")

    def stop_all(self) -> None:
        """停止所有消费者"""
        consumers = self.config.get("consumers", {})
        stopped = 0

        for name in consumers:
            if self.stop(name):
                stopped += 1

        print(f"\n✅ 已停止 {stopped}/{len(consumers)} 个消费者")

    def show_bots(self) -> None:
        """显示所有已注册的机器人"""
        print("\n[已注册机器人]\n")

        try:
            db = get_db_session()
            bots = db.query(Bot).all()

            if not bots:
                print("  ⚠️  没有注册的机器人")
                return

            for bot in bots:
                status_icon = "🟢" if bot.status == "active" else "🔴"
                print(f"  {status_icon} {bot.bot_id}")
                print(f"      名称: {bot.name}")
                print(f"      渠道: {bot.channel_name}")
                print(f"      状态: {bot.status}")
                print()
        except Exception as e:
            print(f"  ❌ 无法读取机器人列表: {e}")

    def show_mappings(self) -> None:
        """显示消费者-机器人映射关系"""
        print("\n[消费者-机器人映射]\n")

        try:
            db = get_db_session()
            result = db.execute(
                text("SELECT consumer_name, bot_id FROM consumer_bot_mappings ORDER BY consumer_name, bot_id")
            ).fetchall()

            if not result:
                print("  ⚠️  没有映射关系")
                return

            current_consumer = None
            for row in result:
                consumer, bot_id = row
                if consumer != current_consumer:
                    if current_consumer is not None:
                        print()
                    print(f"  {consumer}:")
                    current_consumer = consumer
                print(f"      → {bot_id}")
            print()
        except Exception as e:
            print(f"  ❌ 无法读取映射关系: {e}")

    def assign(self, consumer_name: str, bot_id: str) -> bool:
        """为消费者分配机器人"""
        try:
            db = get_db_session()
            db.execute(
                text("INSERT INTO consumer_bot_mappings (consumer_name, bot_id) VALUES (:consumer, :bot) ON CONFLICT (consumer_name, bot_id) DO NOTHING"),
                {"consumer": consumer_name, "bot": bot_id}
            )
            db.commit()
            print(f"✅ 已将 {bot_id} 分配给 {consumer_name}")
            return True
        except Exception as e:
            print(f"❌ 分配失败: {e}")
            return False

    def unassign(self, consumer_name: str, bot_id: str) -> bool:
        """取消消费者的机器人分配"""
        try:
            db = get_db_session()
            result = db.execute(
                text("DELETE FROM consumer_bot_mappings WHERE consumer_name = :consumer AND bot_id = :bot"),
                {"consumer": consumer_name, "bot": bot_id}
            )
            db.commit()
            if result.rowcount > 0:
                print(f"✅ 已取消 {consumer_name} 的 {bot_id} 分配")
                return True
            else:
                print(f"⚠️  映射关系不存在")
                return False
        except Exception as e:
            print(f"❌ 取消分配失败: {e}")
            return False

    def interactive(self):
        """交互式菜单"""
        import select

        while True:
            print("\033[2J\033[H")  # 清屏
            self.status()

            print("[命令]")
            print("  <数字> 启动/停止对应消费者")
            print("  [a] 启动全部  [s] 停止全部")
            print("  [m] 管理映射  [b] 查看机器人  [r] 刷新  [q] 退出")

            try:
                choice = input("\n选择操作: ").strip().lower()

                if choice == 'q':
                    print("👋 再见！")
                    break
                elif choice == 'a':
                    self.start_all()
                elif choice == 's':
                    self.stop_all()
                elif choice == 'r':
                    continue
                elif choice == 'b':
                    self.show_bots()
                    input("\n按回车继续...")
                elif choice == 'm':
                    self.interactive_mappings()
                elif choice in self.config.get("consumers", {}):
                    # 切换消费者状态
                    if self._is_running(choice):
                        self.stop(choice)
                    else:
                        self.start(choice)
                    time.sleep(1)
                else:
                    print(f"❌ 无效选择: {choice}")
                    time.sleep(1)

            except (EOFError, KeyboardInterrupt):
                print("\n👋 再见！")
                break

    def interactive_mappings(self):
        """映射关系管理子菜单"""
        while True:
            print("\033[2J\033[H")
            self.show_mappings()

            print("[命令]")
            print("  [assign] <consumer> <bot_id> - 分配机器人")
            print("  [unassign] <consumer> <bot_id> - 取消分配")
            print("  [b] 返回")

            try:
                cmd_input = input("\n选择操作: ").strip()
                if not cmd_input:
                    continue

                parts = cmd_input.split()
                cmd = parts[0].lower()

                if cmd == 'b':
                    break
                elif cmd == 'assign' and len(parts) == 3:
                    self.assign(parts[1], parts[2])
                    input("\n按回车继续...")
                elif cmd == 'unassign' and len(parts) == 3:
                    self.unassign(parts[1], parts[2])
                    input("\n按回车继续...")
                else:
                    print("❌ 命令格式错误")
                    time.sleep(1)

            except (EOFError, KeyboardInterrupt):
                break


def main():
    """主函数"""
    import argparse

    parser = argparse.ArgumentParser(
        description="Astra Gateway RPA Manager",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s status                          # 查看状态
  %(prog)s start claude_code               # 启动消费者
  %(prog)s stop claude_code                # 停止消费者
  %(prog)s restart claude_code             # 重启消费者
  %(prog)s start --all                     # 启动全部
  %(prog)s stop --all                      # 停止全部
  %(prog)s bots                            # 查看机器人
  %(prog)s mappings                        # 查看映射
  %(prog)s assign claude_code astra        # 分配机器人
  %(prog)s unassign claude_code astra      # 取消分配
  %(prog)s                                 # 交互式菜单
        """
    )

    parser.add_argument('command', nargs='?', help='命令')
    parser.add_argument('arg1', nargs='?', help='参数1（消费者名称）')
    parser.add_argument('arg2', nargs='?', help='参数2（机器人ID）')

    args = parser.parse_args()

    manager = RPAManager()

    # 如果没有参数，进入交互模式
    if not args.command:
        manager.interactive()
        return

    # 执行命令
    command = args.command.lower()

    if command == 'status':
        manager.status()
    elif command == 'start':
        if args.arg1 == '--all':
            manager.start_all()
        elif args.arg1:
            manager.start(args.arg1)
        else:
            print("❌ 请指定消费者名称或使用 --all")
    elif command == 'stop':
        if args.arg1 == '--all':
            manager.stop_all()
        elif args.arg1:
            manager.stop(args.arg1)
        else:
            print("❌ 请指定消费者名称或使用 --all")
    elif command == 'restart':
        if args.arg1:
            manager.restart(args.arg1)
        else:
            print("❌ 请指定消费者名称")
    elif command == 'bots':
        manager.show_bots()
    elif command == 'mappings':
        manager.show_mappings()
    elif command == 'assign':
        if args.arg1 and args.arg2:
            manager.assign(args.arg1, args.arg2)
        else:
            print("❌ 用法: assign <consumer_name> <bot_id>")
    elif command == 'unassign':
        if args.arg1 and args.arg2:
            manager.unassign(args.arg1, args.arg2)
        else:
            print("❌ 用法: unassign <consumer_name> <bot_id>")
    else:
        print(f"❌ 未知命令: {command}")
        parser.print_help()


if __name__ == "__main__":
    main()
