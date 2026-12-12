import os
import random
import sqlite3

import discord
from discord import app_commands
from discord.ext import commands

TOKEN = os.getenv("DISCORD_TOKEN")
DB_PATH = "xu.db"
STARTING_BALANCE = 10_000
UNIT_VALUE = 1_000  # Nút 1-16 tương ứng 1.000-16.000 xu

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)


def connect_db():
    return sqlite3.connect(DB_PATH)


def init_db():
    with connect_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER NOT NULL
            )
        """)


def ensure_user(user_id: int):
    with connect_db() as db:
        db.execute(
            "INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, ?)",
            (user_id, STARTING_BALANCE),
        )


def get_balance(user_id: int) -> int:
    ensure_user(user_id)
    with connect_db() as db:
        row = db.execute(
            "SELECT balance FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
    return int(row[0])


def change_balance(user_id: int, amount: int):
    ensure_user(user_id)
    with connect_db() as db:
        db.execute(
            "UPDATE users SET balance = balance + ? WHERE user_id = ?",
            (amount, user_id),
        )


def transfer_balance(sender_id: int, receiver_id: int, amount: int) -> tuple[bool, int]:
    """Chuyển xu an toàn; trả về (thành_công, số_dư_người_gửi)."""
    ensure_user(sender_id)
    ensure_user(receiver_id)
    with connect_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT balance FROM users WHERE user_id = ?", (sender_id,)
        ).fetchone()
        balance = int(row[0])
        if balance < amount:
            db.rollback()
            return False, balance
        db.execute(
            "UPDATE users SET balance = balance - ? WHERE user_id = ?",
            (amount, sender_id),
        )
        db.execute(
            "UPDATE users SET balance = balance + ? WHERE user_id = ?",
            (amount, receiver_id),
        )
        return True, balance - amount


# Trạng thái Nối Từ theo từng kênh (sẽ mất khi bot khởi động lại).
noitu_games: dict[int, dict] = {}
NOITU_START_WORDS = ["học sinh", "bông hoa", "xe đạp", "mặt trời", "quyển sách"]


def normalize_phrase(value: str) -> str:
    return " ".join(value.lower().strip().split())


class TaiXiuView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.amount_units = 1
        self.side = "Xỉu"
        self.finished = False

        # 16 nút chọn mức cược
        for number in range(1, 17):
            button = discord.ui.Button(
                label=str(number),
                style=discord.ButtonStyle.primary if number == 1 else discord.ButtonStyle.secondary,
                row=(number - 1) // 5,
            )

            async def choose_amount(interaction: discord.Interaction, n=number):
                if not await self.check_owner(interaction):
                    return
                self.amount_units = n
                await self.refresh(interaction)

            button.callback = choose_amount
            self.add_item(button)

        # Chọn cửa Tài / Xỉu
        tai_button = discord.ui.Button(
            label="🔴 TÀI",
            style=discord.ButtonStyle.danger,
            row=3,
        )
        xiu_button = discord.ui.Button(
            label="🔵 XỈU",
            style=discord.ButtonStyle.primary,
            row=3,
        )

        async def choose_tai(interaction: discord.Interaction):
            if await self.check_owner(interaction):
                self.side = "Tài"
                await self.refresh(interaction)

        async def choose_xiu(interaction: discord.Interaction):
            if await self.check_owner(interaction):
                self.side = "Xỉu"
                await self.refresh(interaction)

        tai_button.callback = choose_tai
        xiu_button.callback = choose_xiu
        self.add_item(tai_button)
        self.add_item(xiu_button)

        confirm = discord.ui.Button(
            label="🎲 XÁC NHẬN CƯỢC",
            style=discord.ButtonStyle.success,
            row=4,
        )
        cancel = discord.ui.Button(
            label="Hủy",
            style=discord.ButtonStyle.secondary,
            row=4,
        )

        async def confirm_bet(interaction: discord.Interaction):
            if not await self.check_owner(interaction):
                return
            await self.play(interaction)

        async def cancel_bet(interaction: discord.Interaction):
            if not await self.check_owner(interaction):
                return
            self.finished = True
            await interaction.response.edit_message(
                content="Đã hủy lượt cược.", view=None
            )

        confirm.callback = confirm_bet
        cancel.callback = cancel_bet
        self.add_item(confirm)
        self.add_item(cancel)

    async def check_owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Đây không phải lượt chơi của bạn.", ephemeral=True
            )
            return False
        if self.finished:
            await interaction.response.send_message(
                "Lượt chơi này đã kết thúc.", ephemeral=True
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        stake = self.amount_units * UNIT_VALUE
        content = (
            f"🎲 **TÀI XỈU**\n"
            f"Chọn mức cược: **{self.amount_units}** "
            f"({stake:,} xu)\n"
            f"Cửa đã chọn: **{self.side}**\n"
            f"Số dư: **{get_balance(self.owner_id):,} xu**\n\n"
            "Nhấn **XÁC NHẬN CƯỢC** để tung xúc xắc."
        )
        await interaction.response.edit_message(content=content, view=self)

    async def play(self, interaction: discord.Interaction):
        stake = self.amount_units * UNIT_VALUE
        balance = get_balance(self.owner_id)

        if stake > balance:
            await interaction.response.send_message(
                f"Bạn không đủ xu. Số dư hiện tại: {balance:,} xu.",
                ephemeral=True,
            )
            return

        self.finished = True
        change_balance(self.owner_id, -stake)

        dice = [random.randint(1, 6) for _ in range(3)]
        total = sum(dice)
        triple = dice[0] == dice[1] == dice[2]

        # Luật mẫu: bộ ba là nhà cái thắng; 4-10 là Xỉu; 11-17 là Tài.
        result = "Tài" if total >= 11 else "Xỉu"
        won = (not triple) and (result == self.side)

        if won:
            # Đã trừ tiền cược; cộng lại 2 lần tiền cược = nhận tổng x2.
            change_balance(self.owner_id, stake * 2)
            outcome = f"🎉 **Bạn thắng +{stake:,} xu!**"
        else:
            outcome = f"😢 **Bạn thua -{stake:,} xu.**"

        new_balance = get_balance(self.owner_id)
        triple_note = "\nBộ ba: nhà cái thắng." if triple else ""
        content = (
            "🎲 **KẾT QUẢ TÀI XỈU**\n"
            f"Xúc xắc: **{' - '.join(map(str, dice))}**\n"
            f"Tổng điểm: **{total} ({result})**\n"
            f"Cược: **{stake:,} xu vào {self.side}**\n"
            f"{outcome}{triple_note}\n"
            f"💰 Số dư mới: **{new_balance:,} xu**"
        )
        await interaction.response.edit_message(content=content, view=None)


BAU_CUA = {
    "Bầu": "🎃",
    "Cua": "🦀",
    "Tôm": "🦐",
    "Cá": "🐟",
    "Gà": "🐓",
    "Nai": "🦌",
}


class BauCuaView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.animal = "Bầu"
        self.amount_units = 1
        self.finished = False

        animal_select = discord.ui.Select(
            placeholder="Chọn một cửa Bầu Cua",
            options=[
                discord.SelectOption(label=name, emoji=emoji, value=name, default=(name == self.animal))
                for name, emoji in BAU_CUA.items()
            ],
            row=0,
        )

        async def select_animal(interaction: discord.Interaction):
            if not await self.check_owner(interaction):
                return
            self.animal = animal_select.values[0]
            await self.refresh(interaction)

        animal_select.callback = select_animal
        self.add_item(animal_select)

        amount_select = discord.ui.Select(
            placeholder="Chọn mức cược (mỗi đơn vị = 1.000 xu)",
            options=[
                discord.SelectOption(
                    label=f"{n} - {n * UNIT_VALUE:,} xu",
                    value=str(n),
                    default=(n == self.amount_units),
                )
                for n in range(1, 17)
            ],
            row=1,
        )

        async def select_amount(interaction: discord.Interaction):
            if not await self.check_owner(interaction):
                return
            self.amount_units = int(amount_select.values[0])
            await self.refresh(interaction)

        amount_select.callback = select_amount
        self.add_item(amount_select)

        confirm = discord.ui.Button(
            label="🎲 XÁC NHẬN CƯỢC",
            style=discord.ButtonStyle.success,
            row=2,
        )
        cancel = discord.ui.Button(
            label="Hủy",
            style=discord.ButtonStyle.secondary,
            row=2,
        )

        async def confirm_bet(interaction: discord.Interaction):
            if await self.check_owner(interaction):
                await self.play(interaction)

        async def cancel_bet(interaction: discord.Interaction):
            if not await self.check_owner(interaction):
                return
            self.finished = True
            await interaction.response.edit_message(content="Đã hủy lượt Bầu Cua.", view=None)

        confirm.callback = confirm_bet
        cancel.callback = cancel_bet
        self.add_item(confirm)
        self.add_item(cancel)

    async def check_owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Đây không phải lượt chơi của bạn.", ephemeral=True)
            return False
        if self.finished:
            await interaction.response.send_message("Lượt chơi này đã kết thúc.", ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        stake = self.amount_units * UNIT_VALUE
        content = (
            f"🎲 **BẦU CUA**\n"
            f"Cửa đã chọn: **{BAU_CUA[self.animal]} {self.animal}**\n"
            f"Tiền cược: **{stake:,} xu**\n"
            f"Số dư: **{get_balance(self.owner_id):,} xu**\n\n"
            "Chọn cửa và mức cược, sau đó nhấn **XÁC NHẬN CƯỢC**."
        )
        await interaction.response.edit_message(content=content, view=self)

    async def play(self, interaction: discord.Interaction):
        stake = self.amount_units * UNIT_VALUE
        balance = get_balance(self.owner_id)
        if stake > balance:
            await interaction.response.send_message(
                f"Bạn không đủ xu. Số dư hiện tại: {balance:,} xu.", ephemeral=True
            )
            return

        self.finished = True
        change_balance(self.owner_id, -stake)
        dice = [random.choice(list(BAU_CUA.keys())) for _ in range(3)]
        matches = dice.count(self.animal)

        if matches:
            # Hoàn lại tiền cược và trả thêm stake cho mỗi lần cửa xuất hiện.
            payout = stake * (matches + 1)
            change_balance(self.owner_id, payout)
            outcome = f"🎉 **Trúng {matches} {BAU_CUA[self.animal]}! Nhận {payout:,} xu.**"
        else:
            outcome = f"😢 **Không trúng! Thua {stake:,} xu.**"

        new_balance = get_balance(self.owner_id)
        dice_text = " - ".join(f"{BAU_CUA[x]} {x}" for x in dice)
        content = (
            "🎲 **KẾT QUẢ BẦU CUA**\n"
            f"Xúc xắc: **{dice_text}**\n"
            f"Cửa cược: **{BAU_CUA[self.animal]} {self.animal}**\n"
            f"Tiền cược: **{stake:,} xu**\n"
            f"{outcome}\n"
            f"💰 Số dư mới: **{new_balance:,} xu**"
        )
        await interaction.response.edit_message(content=content, view=None)


# ===== 4 trò chơi bổ sung (dùng chung số dư xu trong xu.db) =====

def place_bet(user_id: int, amount: int) -> tuple[bool, int]:
    """Trừ cược nếu đủ số dư; trả về (thành_công, số_dư_sau_cược)."""
    ensure_user(user_id)
    with connect_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT balance FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        balance = int(row[0])
        if amount <= 0 or balance < amount:
            db.rollback()
            return False, balance
        db.execute(
            "UPDATE users SET balance = balance - ? WHERE user_id = ?",
            (amount, user_id),
        )
        return True, balance - amount


@bot.tree.command(name="dabong", description="Đá bóng sút penalty cược xu")
@app_commands.describe(
    so_xu="Số xu cược",
    huong="Chọn hướng sút bóng"
)
@app_commands.choices(huong=[
    app_commands.Choice(name="Góc trái", value="Trái"),
    app_commands.Choice(name="Chính giữa", value="Giữa"),
    app_commands.Choice(name="Góc phải", value="Phải"),
])
async def dabong(
    interaction: discord.Interaction,
    so_xu: app_commands.Range[int, 1, 5_000_000_000],
    huong: app_commands.Choice[str],
):
    ok, balance = place_bet(interaction.user.id, so_xu)
    if not ok:
        await interaction.response.send_message(
            f"Bạn không đủ xu hoặc mức cược không hợp lệ. Số dư: **{balance:,} xu**.",
            ephemeral=True,
        )
        return
    keeper = random.choice(["Trái", "Giữa", "Phải"])
    goal = huong.value != keeper
    if goal:
        payout = so_xu * 2
        change_balance(interaction.user.id, payout)
        result = f"⚽ VÀO!!! Bạn nhận lại **{payout:,} xu** (lãi {so_xu:,} xu)."
    else:
        result = f"🧤 Thủ môn bắt được bóng! Bạn mất **{so_xu:,} xu**."
    await interaction.response.send_message(
        f"⚽ **ĐÁ BÓNG PENALTY**\n"
        f"Bạn sút: **{huong.value}** | Thủ môn đổ người: **{keeper}**\n"
        f"{result}\n💰 Số dư: **{get_balance(interaction.user.id):,} xu**"
    )


@bot.tree.command(name="maybay", description="Trò máy bay: chọn hệ số rút thưởng")
@app_commands.describe(
    so_xu="Số xu cược",
    rut_tai="Hệ số muốn rút thưởng, từ 1.1 đến 5.0"
)
async def maybay(
    interaction: discord.Interaction,
    so_xu: app_commands.Range[int, 1, 5_000_000_000],
    rut_tai: app_commands.Range[float, 1.1, 5.0],
):
    ok, balance = place_bet(interaction.user.id, so_xu)
    if not ok:
        await interaction.response.send_message(
            f"Bạn không đủ xu hoặc mức cược không hợp lệ. Số dư: **{balance:,} xu**.",
            ephemeral=True,
        )
        return
    # Điểm máy bay rơi được tạo ngẫu nhiên trong khoảng 1.00x–6.00x.
    crash = random.uniform(1.0, 6.0)
    if crash >= rut_tai:
        payout = int(so_xu * rut_tai)
        change_balance(interaction.user.id, payout)
        result = (
            f"✈️ Máy bay đạt **{rut_tai:.2f}x** trước khi rơi ở **{crash:.2f}x**!\n"
            f"🎉 Bạn nhận **{payout:,} xu** (lãi {payout - so_xu:,} xu)."
        )
    else:
        result = (
            f"💥 Máy bay rơi ở **{crash:.2f}x**, chưa tới mức rút **{rut_tai:.2f}x**.\n"
            f"Bạn mất **{so_xu:,} xu**."
        )
    await interaction.response.send_message(
        f"✈️ **MÁY BAY**\n{result}\n"
        f"💰 Số dư: **{get_balance(interaction.user.id):,} xu**"
    )


@bot.tree.command(name="xoso", description="Mua một số xổ số từ 00 đến 99")
@app_commands.describe(so_xu="Số xu cược", con_so="Chọn số từ 00 đến 99")
async def xoso(
    interaction: discord.Interaction,
    so_xu: app_commands.Range[int, 1, 5_000_000_000],
    con_so: app_commands.Range[int, 0, 99],
):
    ok, balance = place_bet(interaction.user.id, so_xu)
    if not ok:
        await interaction.response.send_message(
            f"Bạn không đủ xu hoặc mức cược không hợp lệ. Số dư: **{balance:,} xu**.",
            ephemeral=True,
        )
        return
    ket_qua = random.randint(0, 99)
    if con_so == ket_qua:
        payout = so_xu * 20
        change_balance(interaction.user.id, payout)
        result = f"🎉 TRÚNG ĐỘC ĐẮC! Nhận **{payout:,} xu** (lãi {payout - so_xu:,} xu)."
    else:
        result = f"😢 Không trúng, bạn mất **{so_xu:,} xu**."
    await interaction.response.send_message(
        f"🎟️ **XỔ SỐ**\nBạn chọn: **{con_so:02d}**\n"
        f"Kết quả: **{ket_qua:02d}**\n{result}\n"
        f"💰 Số dư: **{get_balance(interaction.user.id):,} xu**"
    )


@bot.tree.command(name="xocdia", description="Xóc đĩa chẵn/lẻ cược xu")
@app_commands.describe(so_xu="Số xu cược", cua="Chọn chẵn hoặc lẻ")
@app_commands.choices(cua=[
    app_commands.Choice(name="Chẵn", value="Chẵn"),
    app_commands.Choice(name="Lẻ", value="Lẻ"),
])
async def xocdia(
    interaction: discord.Interaction,
    so_xu: app_commands.Range[int, 1, 5_000_000_000],
    cua: app_commands.Choice[str],
):
    ok, balance = place_bet(interaction.user.id, so_xu)
    if not ok:
        await interaction.response.send_message(
            f"Bạn không đủ xu hoặc mức cược không hợp lệ. Số dư: **{balance:,} xu**.",
            ephemeral=True,
        )
        return
    coins = [random.choice(["Sấp", "Ngửa"]) for _ in range(4)]
    heads = coins.count("Ngửa")
    result_side = "Chẵn" if heads % 2 == 0 else "Lẻ"
    if cua.value == result_side:
        payout = so_xu * 2
        change_balance(interaction.user.id, payout)
        result = f"🎉 Bạn thắng, nhận **{payout:,} xu** (lãi {so_xu:,} xu)!"
    else:
        result = f"😢 Bạn thua **{so_xu:,} xu**."
    await interaction.response.send_message(
        f"🥣 **XÓC ĐĨA**\n"
        f"Kết quả: **{' - '.join(coins)}** ({heads} mặt ngửa)\n"
        f"Cửa ra: **{result_side}** | Bạn chọn: **{cua.value}**\n"
        f"{result}\n💰 Số dư: **{get_balance(interaction.user.id):,} xu**"
    )



@bot.event
async def on_ready():
    init_db()
    try:
        synced = await bot.tree.sync()
        print(f"Đã đăng nhập: {bot.user} | Đồng bộ {len(synced)} lệnh")
    except Exception as error:
        print("Không đồng bộ được lệnh:", error)


@bot.tree.command(name="coin", description="Xem số dư xu của bạn")
async def coin(interaction: discord.Interaction):
    balance = get_balance(interaction.user.id)
    await interaction.response.send_message(
        f"💰 {interaction.user.mention}, số dư hiện tại: **{balance:,} xu**"
    )


@bot.tree.command(name="taixiu", description="Mở bảng cược Tài Xỉu")
async def taixiu(interaction: discord.Interaction):
    balance = get_balance(interaction.user.id)
    view = TaiXiuView(interaction.user.id)
    await interaction.response.send_message(
        f"🎲 **TÀI XỈU**\n"
        f"Chọn mức cược và cửa Tài/Xỉu.\n"
        f"Số dư hiện tại: **{balance:,} xu**\n"
        f"Mức cược mỗi nút: 1.000 xu.",
        view=view,
    )


@bot.tree.command(name="baucua", description="Mở bảng cược Bầu Cua")
async def baucua(interaction: discord.Interaction):
    balance = get_balance(interaction.user.id)
    view = BauCuaView(interaction.user.id)
    await interaction.response.send_message(
        f"🎲 **BẦU CUA**\n"
        "Chọn một trong 6 cửa và mức cược từ 1.000 đến 16.000 xu.\n"
        f"Số dư hiện tại: **{balance:,} xu**",
        view=view,
    )


@bot.tree.command(name="give", description="Chuyển xu cho thành viên khác")
@app_commands.describe(thanh_vien="Người nhận xu", so_xu="Số xu muốn chuyển")
async def give(
    interaction: discord.Interaction,
    thanh_vien: discord.Member,
    so_xu: app_commands.Range[int, 1, 5_000_000_000],
):
    if thanh_vien.bot:
        await interaction.response.send_message("Bạn không thể chuyển xu cho bot.", ephemeral=True)
        return
    if thanh_vien.id == interaction.user.id:
        await interaction.response.send_message("Bạn không thể chuyển xu cho chính mình.", ephemeral=True)
        return

    success, remaining = transfer_balance(interaction.user.id, thanh_vien.id, so_xu)
    if not success:
        await interaction.response.send_message(
            f"Bạn không đủ xu. Số dư hiện tại: **{remaining:,} xu**.", ephemeral=True
        )
        return

    receiver_balance = get_balance(thanh_vien.id)
    await interaction.response.send_message(
        f"🎁 {interaction.user.mention} đã chuyển **{so_xu:,} xu** cho {thanh_vien.mention}.\n"
        f"Số dư của bạn: **{remaining:,} xu**.\n"
        f"Số dư người nhận: **{receiver_balance:,} xu**."
    )


@bot.tree.command(name="noitu", description="Bắt đầu trò chơi Nối Từ trong kênh này")
async def noitu(interaction: discord.Interaction):
    if interaction.channel_id is None:
        await interaction.response.send_message("Không xác định được kênh để chơi.", ephemeral=True)
        return
    if interaction.channel_id in noitu_games:
        await interaction.response.send_message(
            "Kênh này đang có ván Nối Từ. Hãy nối tiếp từ đang chờ hoặc dùng /dungnoitu.",
            ephemeral=True,
        )
        return
    phrase = random.choice(NOITU_START_WORDS)
    noitu_games[interaction.channel_id] = {
        "last_word": normalize_phrase(phrase).split()[-1],
        "used": {normalize_phrase(phrase)},
        "last_phrase": normalize_phrase(phrase),
        "starter_id": interaction.user.id,
    }
    await interaction.response.send_message(
        f"🔤 **BẮT ĐẦU NỐI TỪ!**\nTừ đầu tiên: **{phrase}**\n"
        f"Người tiếp theo hãy gửi một cụm từ bắt đầu bằng **{phrase.split()[-1]}**.\n"
        "Ví dụ: `học sinh` → `sinh nhật` → `nhật ký`."
    )


@bot.tree.command(name="dungnoitu", description="Kết thúc trò chơi Nối Từ trong kênh này")
async def dungnoitu(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message(
            "Bạn cần quyền Manage Messages để kết thúc ván.", ephemeral=True
        )
        return
    game = noitu_games.pop(interaction.channel_id, None)
    if game is None:
        await interaction.response.send_message("Kênh này hiện không có ván Nối Từ.", ephemeral=True)
        return
    await interaction.response.send_message("🛑 Ván Nối Từ đã kết thúc.")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None or message.channel.id not in noitu_games:
        return

    phrase = normalize_phrase(message.content)
    # Chỉ nhận cụm từ gồm ít nhất hai từ, không nhận lệnh slash hay tin nhắn rỗng.
    if len(phrase.split()) < 2 or phrase.startswith("/"):
        return

    game = noitu_games[message.channel.id]
    first_word = phrase.split()[0]
    if first_word != game["last_word"]:
        return

    if phrase in game["used"]:
        await message.reply("Cụm từ này đã được dùng rồi! Hãy nghĩ cụm từ khác.")
        return

    game["used"].add(phrase)
    game["last_phrase"] = phrase
    game["last_word"] = phrase.split()[-1]
    await message.add_reaction("✅")
    await message.channel.send(
        f"Đến lượt nối từ **{game['last_word']}**!"
    )


@bot.tree.command(name="addxu", description="Admin cộng xu cho thành viên")
@app_commands.describe(thanh_vien="Người nhận xu", so_xu="Số xu muốn cộng")
@app_commands.checks.has_permissions(administrator=True)
async def addxu(
    interaction: discord.Interaction,
    thanh_vien: discord.Member,
    so_xu: app_commands.Range[int, 1, 5_000_000_000],
):
    change_balance(thanh_vien.id, so_xu)
    balance = get_balance(thanh_vien.id)
    await interaction.response.send_message(
        f"Đã cộng **{so_xu:,} xu** cho {thanh_vien.mention}. "
        f"Số dư mới: **{balance:,} xu**."
    )


@addxu.error
async def addxu_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        message = "Bạn cần quyền Administrator để dùng lệnh này."
    else:
        message = "Có lỗi xảy ra khi thực hiện lệnh."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError(
            "Chưa có DISCORD_TOKEN. Hãy đặt biến môi trường DISCORD_TOKEN trước khi chạy."
        )
    init_db()
    bot.run(TOKEN)
