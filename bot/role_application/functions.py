import functools

import discord
import requests
from json import JSONDecodeError
from loguru import logger

from core import (
    LEADER_ROLE, OFICER_ROLE, TREASURER_ROLE, ANSWERS_IF_NO_ROLE
)

# Базовый URL для активов Аллодов
BASE_ASSET_URL = "https://assets.allodswiki.ru/"


def _make_full_url(image_path: str | None) -> str | None:
    """Вспомогательная функция: превращает относительный путь в полный URL"""
    if not image_path:
        return None
    if image_path.startswith('http'):
        return image_path
    # API v2 отдаёт пути иконок без расширения файла — без него сервер активов вернёт 404
    if not image_path.endswith(('.webp', '.png', '.jpg', '.jpeg', '.gif')):
        image_path = f'{image_path}.webp'
    return f"{BASE_ASSET_URL}{image_path}"


def character_lookup(server: int, name: str) -> dict | str | None:
    """
    Функция для получения информации об игроке через оружейку (API v2).
    """
    lookup_name = name
    logger.info(f"[character_lookup] Начало поиска: name='{lookup_name}', server={server}")

    # 1. Поиск персонажа (v2)
    look_response = requests.post(
        'https://api.allodswiki.ru/api/v2/public/armory/avatars',
        headers={
            'X-Site': 'allodswiki.ru',
            'Content-Type': 'application/json'
        },
        json={"search": lookup_name, "server": server}
    )

    logger.info(f"[character_lookup] Статус ответа на поиск: {look_response.status_code}")

    try:
        response_json = look_response.json()
        lookup_response = response_json.get('items', [])
        logger.info(f"[character_lookup] Найдено персонажей: {len(lookup_response)}")
    except JSONDecodeError as e:
        logger.error(f'[character_lookup] Упал сайт оружейки или вернул не JSON! {e}')
        return 'Bad site work'

    if not lookup_response or len(lookup_response) == 0:
        logger.warning(f"[character_lookup] Персонаж '{lookup_name}' не найден на сервере {server}")
        return None

    data_id = lookup_response[0]['id']
    logger.info(f"[character_lookup] Найден персонаж с ID: {data_id}")

    # 2. Запрос детальной информации (v2)
    lookup_url = f'https://api.allodswiki.ru/api/v2/public/armory/avatars/{data_id}'
    char_info_response = requests.get(
        lookup_url,
        headers={'X-Site': 'allodswiki.ru'}
    )

    logger.info(f"[character_lookup] Статус ответа на детали: {char_info_response.status_code}")

    try:
        char_info = char_info_response.json()
    except JSONDecodeError:
        logger.error(f'[character_lookup] Ошибка парсинга JSON деталей!')
        return 'Bad site work'

    # 3. В API v2 ответ плоский, ключа 'data' больше нет!
    char_data = char_info
    if not char_data or not isinstance(char_data, dict):
        logger.warning(f"[character_lookup] Ответ API не является словарем или пуст")
        return None

    if char_data.get('name') != lookup_name:
        logger.warning(f"[character_lookup] Имена не совпадают! API вернул '{char_data.get('name')}'")
        return None

    player_parms = {}
    player_parms['nickname'] = lookup_name
    player_parms['greatness'] = char_data.get('greatness')
    player_parms['class'] = char_data.get('class')

    player_parms['faction'] = char_data.get('faction')
    player_parms['guild'] = char_data.get('guild')
    player_parms['level'] = char_data.get('level')
    player_parms['gear_score'] = char_data.get('gear_score')

    logger.info(f"[character_lookup] Базовые данные собраны")

    # 4. В API v2 экипировка теперь называется "equipment" и это СПИСОК
    equipment = char_data.get('equipment', [])
    logger.debug(f"[character_lookup] Получено предметов экипировки: {len(equipment)}")

    # Вспомогательная функция для безопасного поиска предмета в списке
    def get_item_by_slot(place: str, position: int) -> dict | None:
        for eq in equipment:
            if eq.get('place') == place and eq.get('position') == position:
                item = eq.get('item')
                if isinstance(item, dict):
                    return item
        return None

    # 5. Поиск Эмблемы (position 19, place 'primary')

    emblem = get_item_by_slot('primary', 19)
    if emblem:
        player_parms['emblem'] = {
            "name": emblem.get('name'),
            # ИСПРАВЛЕНИЕ: Преобразуем относительный путь в полный URL
            "image_url": _make_full_url(emblem.get('image'))
        }
        logger.debug(f"[character_lookup] Найдена эмблема: {emblem.get('name')}")

    # 6. Поиск Драконьего артефакта (position 19, place 'secondary')
    dragon_emblem = get_item_by_slot('secondary', 19)
    if dragon_emblem:
        player_parms['dragon_emblem'] = {
            "name": dragon_emblem.get('name'),
            # ИСПРАВЛЕНИЕ: Преобразуем относительный путь в полный URL
            "image_url": _make_full_url(dragon_emblem.get('image'))
        }
        logger.debug(f"[character_lookup] Найден драконий артефакт: {dragon_emblem.get('name')}")

    # 7. Поиск Артефакта Наследия Богов (id == 14078)
    artifact = next(
        (eq.get('item') for eq in equipment if isinstance(eq.get('item'), dict) and eq['item'].get('id') == 14078),
        None
    )
    if artifact:
        player_parms['artifact'] = {
            "name": artifact.get('name'),
            # ИСПРАВЛЕНИЕ: Преобразуем относительный путь в полный URL
            "image_url": _make_full_url(artifact.get('image')),
            "level": artifact.get('level')
        }
        logger.info(f"[character_lookup] Найден артефакт: {artifact.get('name')}")

    logger.info(f"[character_lookup] Успешно собраны все данные для '{lookup_name}'")
    return player_parms


def has_required_role(user: discord.Member | discord.User | None):
    """Проверка на наличие требуемых ролей у пользователя.
    """
    return (
        discord.utils.get(user.roles, name=LEADER_ROLE) or
        discord.utils.get(user.roles, name=TREASURER_ROLE) or
        discord.utils.get(user.roles, name=OFICER_ROLE)
    )

def require_role(func):
    """Декоратор для проверки наличия роли с доступом к команде бота"""
    @functools.wraps(func)
    async def wrapper(self, interaction: discord.Interaction, *args, **kwargs):
        await interaction.response.defer(invisible=False, ephemeral=True)
        if not has_required_role(interaction.user):
            return await interaction.followup.send(ANSWERS_IF_NO_ROLE, delete_after=2)
        return await func(self, interaction, *args, **kwargs)
    return wrapper