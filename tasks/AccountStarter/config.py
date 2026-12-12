"""Schedule and resource choices for the currently logged-in role."""

from enum import Enum

from pydantic import Field
from tasks.Component.config_base import ConfigBase, Time
from tasks.Component.config_scheduler import Scheduler


class StarterPack(str, Enum):
    FREE = 'free_only'
    NEWBIE = 'newbie_498'
    ONI = 'oni_30'


class AccountStarterConfig(ConfigBase):
    limit_time: Time = Field(default=Time(3, 0, 0))
    switch_system_shikigami: bool = Field(default=True)
    exploration_battle_lock: bool = Field(default=True)
    pack_choice: StarterPack = Field(default=StarterPack.FREE, description='starter_pack_choice_help')


class AccountStarter(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    account_starter_config: AccountStarterConfig = Field(default_factory=AccountStarterConfig)
