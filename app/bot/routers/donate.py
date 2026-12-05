"""Donation table, requisites and four-step purchase application."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import (
    BTN_DONATE,
    CB_DONATE_PAID,
    CB_DONATE_REQUISITES,
    cancel_menu,
    currency_menu,
    donate_menu,
    donation_catalog_menu,
    donation_set_menu,
    packages_menu,
)
from app.bot.media import FormError, text_value, validate_image
from app.bot.states import DonationForm
from app.config import Settings
from app.notify import Notifier
from app.tickets.cards import donation_card
from app.tickets.model import Currency
from app.tickets.service import DonationService

router = Router(name="donate")


def _currency(value: object) -> Currency:
    try:
        return Currency(str(value or "RUB").upper())
    except ValueError:
        return Currency.RUB


def _catalog(settings: Settings) -> list[dict[str, Any]]:
    path = Path(settings.kb_dir) / "donate_privileges.yaml"
    if not path.is_file():
        return []
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sets = loaded.get("sets", [])
    return sets if isinstance(sets, list) else []


CATALOG_MIN_RUB = 40
CATALOG_MAX_RUB = 800


def _price(rub: object, uzs: object, stars: object) -> str:
    """Return one catalog price in the owner's 40..800 RUB range.

    The YAML is already priced by rarity, but this clamp is the last line of
    defence against stale/imported rows ever showing a price outside the limit.
    """
    try:
        value = max(CATALOG_MIN_RUB, min(CATALOG_MAX_RUB, int(float(str(rub)))))
    except (TypeError, ValueError):
        value = CATALOG_MAX_RUB
    return f"{value} ₽ / {value * 135} сум / {max(1, round(value * 0.67))} ⭐"


def _catalog_text(sets: list[dict[str, Any]], page: int, page_size: int = 8) -> str:
    start = page * page_size
    lines = [
        "Каталог донат-предметов Aetherlyn.",
        "Наборы брони и оружия. Цены указаны за предмет; броня — за полный комплект.",
        "",
    ]
    for number, item in enumerate(sets[start : start + page_size], start=start + 1):
        lines.append(f"{number}. {item.get('name')} · {item.get('rarity')}")
    lines.extend(["", "Источник: #Aetherlyn #donate"])
    return "\n".join(lines)


def _set_text(item: dict[str, Any]) -> str:
    lines = [f"Набор «{item.get('name')}»", f"Редкость: {item.get('rarity')}"]
    armor = item.get("armor")
    if isinstance(armor, dict):
        lines.append(
            f"Броня (комплект): {_price(armor.get('rub'), armor.get('uzs'), armor.get('stars'))}"
        )
    enchantments = item.get("armor_enchantments")
    if enchantments:
        lines.append(f"Зачарования брони: {enchantments}")
    lines.extend(["", "Предметы:"])
    for entry in item.get("items", []):
        if not isinstance(entry, dict):
            continue
        lines.append(
            f"• {entry.get('slot')} — {_price(entry.get('rub'), entry.get('uzs'), entry.get('stars'))}"
        )
        description = str(entry.get("description") or "")
        if description:
            lines.append(f"  {description[:220]}")
    lines.extend(
        [
            "",
            "Промокод и выдача — после оплаты и проверки чека.",
            "Источник: #Aetherlyn #donate",
        ]
    )
    return "\n".join(lines)[:3900]


async def _send_donation(message: Message, donations: DonationService) -> None:
    await message.answer(donations.message, reply_markup=donate_menu())
    await message.answer(
        "Выберите пакет в заявке после оплаты. Промокод выдаётся только после проверки чека владельцем.",
    )


@router.message(Command("donate"))
@router.message(F.text == BTN_DONATE)
async def donate_entry(message: Message, donations: DonationService) -> None:
    await _send_donation(message, donations)


@router.callback_query(F.data == "donate:menu")
async def donate_callback(callback: CallbackQuery, donations: DonationService) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _send_donation(callback.message, donations)


@router.callback_query(F.data.startswith("donate:catalog:"))
async def donation_catalog(callback: CallbackQuery, settings: Settings) -> None:
    raw = (callback.data or "").split(":")[-1]
    try:
        page = max(0, int(raw))
    except ValueError:
        page = 0
    sets = _catalog(settings)
    await callback.answer()
    if not isinstance(callback.message, Message):
        return
    if not sets:
        await callback.message.answer("Каталог пока пуст. Передал вопрос администратору.")
        return
    page_size = 8
    pages = max(1, (len(sets) + page_size - 1) // page_size)
    page = min(page, pages - 1)
    start = page * page_size
    buttons = [
        (start + offset, str(item.get("name") or ""), str(item.get("rarity") or ""))
        for offset, item in enumerate(sets[start : start + page_size])
        if isinstance(item, dict)
    ]
    await callback.message.answer(
        _catalog_text(sets, page), reply_markup=donation_catalog_menu(buttons, page, pages)
    )


@router.callback_query(F.data.startswith("donate:set:"))
async def donation_set(callback: CallbackQuery, settings: Settings) -> None:
    parts = (callback.data or "").split(":")
    try:
        index = int(parts[2])
        page = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer("Некорректный набор", show_alert=True)
        return
    sets = _catalog(settings)
    await callback.answer()
    if not isinstance(callback.message, Message) or not 0 <= index < len(sets):
        return
    item = sets[index]
    if not isinstance(item, dict):
        return
    entries = item.get("items", [])
    item_buttons = [
        (item_index, str(entry.get("slot") or ""))
        for item_index, entry in enumerate(entries)
        if isinstance(entry, dict)
    ]
    await callback.message.answer(
        _set_text(item),
        reply_markup=donation_set_menu(index, page, item_buttons),
        parse_mode=None,
    )


async def _begin_catalog_buy(
    callback: CallbackQuery,
    state: FSMContext,
    *,
    label: str,
    rub: int,
    uzs: int,
    stars: int,
    details: str,
) -> None:
    await state.set_state(DonationForm.nickname)
    await state.update_data(
        catalog_item={
            "label": label,
            "rub": rub,
            "uzs": uzs,
            "stars": stars,
            "details": details,
        }
    )
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer(
            f"Покупка: {label}\nЦена: {_price(rub, uzs, stars)}\nШаг 1/3. Введите игровой ник.",
            reply_markup=cancel_menu(),
        )


@router.callback_query(F.data.startswith("donate:buy:"))
async def donation_buy(
    callback: CallbackQuery,
    settings: Settings,
    state: FSMContext,
) -> None:
    parts = (callback.data or "").split(":")
    try:
        index = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer("Некорректный набор", show_alert=True)
        return
    sets = _catalog(settings)
    if not 0 <= index < len(sets) or callback.from_user is None:
        await callback.answer("Набор не найден", show_alert=True)
        return
    item = sets[index]
    if not isinstance(item, dict):
        await callback.answer("Набор не найден", show_alert=True)
        return
    armor = item.get("armor")
    if not isinstance(armor, dict):
        await callback.answer("У набора нет комплекта брони", show_alert=True)
        return
    label = f"Набор «{item.get('name')}» — комплект брони"
    await _begin_catalog_buy(
        callback,
        state,
        label=label,
        rub=int(armor.get("rub") or 0),
        uzs=int(armor.get("uzs") or 0),
        stars=int(armor.get("stars") or 0),
        details=f"Редкость: {item.get('rarity')}; зачарования: {item.get('armor_enchantments')}",
    )


@router.callback_query(F.data.startswith("donate:buyitem:"))
async def donation_buy_item(
    callback: CallbackQuery,
    settings: Settings,
    state: FSMContext,
) -> None:
    parts = (callback.data or "").split(":")
    try:
        set_index = int(parts[2])
        item_index = int(parts[3])
    except (IndexError, ValueError):
        await callback.answer("Некорректный предмет", show_alert=True)
        return
    sets = _catalog(settings)
    if (
        callback.from_user is None
        or not 0 <= set_index < len(sets)
        or not isinstance(sets[set_index], dict)
    ):
        await callback.answer("Набор не найден", show_alert=True)
        return
    item = sets[set_index]
    entries = item.get("items", [])
    if not 0 <= item_index < len(entries) or not isinstance(entries[item_index], dict):
        await callback.answer("Предмет не найден", show_alert=True)
        return
    entry = entries[item_index]
    label = f"{item.get('name')}: {entry.get('slot')}"
    await _begin_catalog_buy(
        callback,
        state,
        label=label,
        rub=int(entry.get("rub") or 0),
        uzs=int(entry.get("uzs") or 0),
        stars=int(entry.get("stars") or 0),
        details=str(entry.get("description") or ""),
    )


@router.callback_query(F.data == CB_DONATE_REQUISITES)
async def requisites_menu(callback: CallbackQuery) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer(
            "Выберите валюту. Полный номер карты показывается только в следующем сообщении.",
            reply_markup=currency_menu(),
        )


@router.callback_query(F.data.startswith("donate:req:"))
async def show_requisites(
    callback: CallbackQuery, state: FSMContext, donations: DonationService
) -> None:
    raw = (callback.data or "").split(":")[-1]
    try:
        currency = Currency(raw)
    except ValueError:
        await callback.answer("Неизвестная валюта", show_alert=True)
        return
    item = donations.requisites(currency)
    await state.update_data(donation_currency=currency.value)
    await callback.answer()
    if not isinstance(callback.message, Message):
        return
    await callback.message.answer(
        f"Реквизиты для {currency.value}:\n"
        f"Полный номер карты: {item.full_card}\n"
        f"Последние 4 цифры: {item.last4}\n"
        "Сумму берите из выбранного пакета. После оплаты нажмите «Донаты» → «Я оплатил».",
    )
    # The full number is intentionally sent only here and is never logged or stored in a ticket.
    await callback.message.answer("Выберите действие:", reply_markup=donate_menu())


@router.callback_query(F.data == CB_DONATE_PAID)
async def start_purchase(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    currency = _currency(data.get("donation_currency"))
    await state.clear()
    await state.update_data(donation_currency=currency.value)
    await state.set_state(DonationForm.nickname)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer("Шаг 1/4. Ваш ник в игре.", reply_markup=cancel_menu())


@router.message(DonationForm.nickname)
async def step_nickname(message: Message, state: FSMContext) -> None:
    try:
        value = text_value(message.text or "", field="Ник", minimum=2, maximum=32)
    except FormError as exc:
        await message.answer(f"{exc}. Попробуйте ещё раз.")
        return
    await state.update_data(nickname=value)
    await state.set_state(DonationForm.telegram)
    await message.answer(
        "Шаг 2/4. Ваш постоянный ник или юзернейм в Telegram.",
        reply_markup=cancel_menu(),
    )


@router.message(DonationForm.telegram)
async def step_telegram(message: Message, state: FSMContext) -> None:
    try:
        value = text_value(message.text or "", field="Telegram", minimum=2, maximum=64)
    except FormError as exc:
        await message.answer(f"{exc}. Попробуйте ещё раз.")
        return
    await state.update_data(telegram=value)
    await state.set_state(DonationForm.screenshot)
    await message.answer(
        "Шаг 3/4. Пришлите скриншот чека (JPEG/PNG/WEBP, до 20 МБ).",
        reply_markup=cancel_menu(),
    )


@router.message(DonationForm.screenshot)
async def step_screenshot(
    message: Message,
    state: FSMContext,
    bot: Bot,
    settings: Settings,
    donations: DonationService,
    notifier: Notifier,
) -> None:
    try:
        media = await validate_image(message, bot, settings)
    except FormError as exc:
        await message.answer(f"{exc}. Пришлите чек ещё раз.")
        return
    await state.update_data(
        screenshot_file_id=media.file_id,
        screenshot_kind=media.kind,
    )
    data = await state.get_data()
    catalog = data.get("catalog_item")
    if isinstance(catalog, dict) and message.from_user is not None:
        ticket, donation = await donations.create_catalog_application(
            user_id=message.from_user.id,
            username=str(data.get("telegram") or message.from_user.username or ""),
            nickname=str(data.get("nickname") or ""),
            label=str(catalog.get("label") or "Донат-предмет"),
            rub=int(catalog.get("rub") or 0),
            uzs=int(catalog.get("uzs") or 0),
            stars=int(catalog.get("stars") or 0),
            details=str(catalog.get("details") or ""),
            screenshot_file_id=media.file_id,
            screenshot_kind=media.kind,
        )
        from app.bot.keyboards import donation_decision

        await notifier.owner_attachment(
            donation_card(donation, ticket_id=ticket.id),
            file_id=media.file_id,
            kind=media.kind,
            markup=donation_decision(donation.id),
        )
        await message.answer(
            f"Заявка №{ticket.id} на покупку отправлена владельцу.\n"
            f"{catalog.get('label')}\n"
            "Оплата — по реквизитам в разделе «Донаты». После проверки чека владелец выдаст предмет."
        )
        await state.clear()
        return
    await state.set_state(DonationForm.package)
    currency = _currency(data.get("donation_currency"))
    labels = [
        (item.id, f"{item.label} — {donations.amount_for(item, currency)}")
        for item in donations.packages
    ]
    await message.answer(
        f"Шаг 4/4. Валюта: {currency.value}. Выберите пакет. Ник: {data.get('nickname')}.",
        reply_markup=packages_menu(labels),
    )


@router.callback_query(DonationForm.package, F.data.startswith("donate:pkg:"))
async def choose_package(
    callback: CallbackQuery,
    state: FSMContext,
    donations: DonationService,
    notifier: Notifier,
    settings: Settings,
) -> None:
    package_id = (callback.data or "").split(":")[-1]
    data = await state.get_data()
    currency = _currency(data.get("donation_currency"))
    if not data.get("nickname") or not data.get("screenshot_file_id"):
        await callback.answer("Заявка устарела. Начните заново.", show_alert=True)
        await state.clear()
        return
    if callback.from_user is None:
        await callback.answer()
        return
    try:
        package = donations.package(package_id)
    except ValueError:
        await callback.answer("Пакет не найден", show_alert=True)
        return
    await state.clear()
    ticket, donation = await donations.create_application(
        user_id=callback.from_user.id,
        username=str(data.get("telegram") or callback.from_user.username or ""),
        nickname=str(data.get("nickname")),
        package_id=package.id,
        screenshot_file_id=str(data.get("screenshot_file_id")),
        screenshot_kind=str(data.get("screenshot_kind") or "photo"),
    )
    card = donation_card(donation, ticket_id=ticket.id)
    from app.bot.keyboards import donation_decision

    mark = donation_decision(donation.id)
    await notifier.owner_attachment(
        card,
        file_id=str(data.get("screenshot_file_id")),
        kind=str(data.get("screenshot_kind") or "photo"),
        markup=mark,
    )
    await notifier.team(card, markup=None)
    await callback.answer("Заявка отправлена")
    if isinstance(callback.message, Message):
        await callback.message.answer(
            f"Заявка #{donation.id} отправлена. Сумма: "
            f"{donations.amount_for(package, currency)}. "
            "Промокод выдаётся только после проверки чека.",
        )


@router.callback_query(F.data.startswith("donate:newreceipt:"))
async def new_receipt_request(
    callback: CallbackQuery,
    state: FSMContext,
    donations: DonationService,
) -> None:
    raw = (callback.data or "").split(":")[-1]
    if not raw.isdigit() or callback.from_user is None:
        await callback.answer("Некорректная заявка", show_alert=True)
        return
    donation = await donations.get(int(raw))
    if donation is None or donation.user_id != callback.from_user.id:
        await callback.answer("Заявка не найдена", show_alert=True)
        return
    await state.set_state(DonationForm.new_receipt)
    await state.update_data(donation_id=donation.id)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer(
            "Пришлите новый скриншот чека одним сообщением.",
            reply_markup=cancel_menu(),
        )


@router.message(DonationForm.new_receipt)
async def new_receipt(
    message: Message,
    state: FSMContext,
    bot: Bot,
    settings: Settings,
    donations: DonationService,
    notifier: Notifier,
) -> None:
    data = await state.get_data()
    donation_id = int(data.get("donation_id") or 0)
    if not donation_id:
        await state.clear()
        await message.answer("Заявка не найдена. Начните заново.")
        return
    try:
        media = await validate_image(message, bot, settings)
    except FormError as exc:
        await message.answer(f"{exc}. Пришлите чек ещё раз.")
        return
    donation = await donations.receive_new_receipt(
        donation_id, file_id=media.file_id, kind=media.kind
    )
    await state.clear()
    from app.bot.keyboards import donation_decision

    card = donation_card(donation, ticket_id=donation.ticket_id)
    await notifier.owner_attachment(
        card,
        file_id=media.file_id,
        kind=media.kind,
        markup=donation_decision(donation.id),
    )
    await message.answer(f"Новый чек по заявке #{donation.id} отправлен владельцу.")
