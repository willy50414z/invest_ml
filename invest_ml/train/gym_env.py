"""Sampled panel env for SB3 training (T3½) — the bridge sampler → MaskablePPO.

:class:`~invest_ml.train.env.TradingEnv` is one *episode* (one symbol's window).
A policy that generalises across the universe must train on episodes drawn from
the whole panel, a fresh one each ``reset`` — so this wraps a
:class:`~invest_ml.train.sampler.PanelEpisodeSampler` in a stable-spaces
``gymnasium.Env`` that SB3 can ``learn`` on directly.

Action masking
--------------
The underlying env forbids changing a position on an untradable bar.  This wrapper
exposes that as ``action_masks()`` — the method sb3-contrib's ``MaskablePPO``
reads (directly or via ``env_method`` on a vectorised env) — so the agent never
wastes probability mass on illegal actions and training matches the masked
rollout used at adjudication.

生死線
------
The sampler is the one place the train/hold-out split is enforced by data, not
ceremony: construct it with ``valid_range=<train range>`` (and pre-cut the panel)
so an episode can never touch the hold-out.  This wrapper samples whatever the
sampler yields; it adds no segment logic of its own.
"""

from __future__ import annotations

import numpy as np
import gymnasium as gym
from gymnasium import spaces

from .cost import TwCostModel
from .env import STATE_COLS, TradingEnv
from .sampler import PanelEpisodeSampler


class SampledTradingEnv(gym.Env):
    """Draw a fresh :class:`TradingEnv` episode from a panel on every ``reset``.

    Parameters
    ----------
    sampler:
        Yields ``(symbol, window)`` episodes.  Its ``feature_columns`` fix the
        observation width, so the spaces are stable across episodes (an SB3
        requirement).
    cost_model:
        Charged on turnover inside each episode's env.
    allow_short:
        ``{short, flat, long}`` when True, else ``{flat, long}``.
    settle_on_done:
        Force-liquidate the open position on the last step so episode P&L is a
        completed round trip.
    seed:
        Seeds episode sampling; ``reset(seed=...)`` reseeds.
    """

    metadata = {"render_modes": []}

    def __init__(
        self,
        sampler: PanelEpisodeSampler,
        cost_model: TwCostModel | None = None,
        *,
        allow_short: bool = False,
        settle_on_done: bool = True,
        seed: int | None = None,
    ) -> None:
        super().__init__()
        self.sampler = sampler
        self.cost_model = cost_model or TwCostModel()
        self.allow_short = allow_short
        self.settle_on_done = settle_on_done
        self._rng = np.random.default_rng(seed)

        n_feat = len(sampler._cols)  # fixed feature width across episodes
        n_obs = n_feat + len(STATE_COLS)
        self.observation_space = spaces.Box(
            low=-np.inf, high=np.inf, shape=(n_obs,), dtype=np.float32
        )
        self.action_space = spaces.Discrete(3 if allow_short else 2)
        self._env: TradingEnv | None = None

    # ── Gymnasium API ────────────────────────────────────────────────────

    def reset(self, *, seed: int | None = None, options: dict | None = None):
        if seed is not None:
            self._rng = np.random.default_rng(seed)
        episode = self.sampler.sample(self._rng)
        self._env = episode.make_env(
            self.cost_model,
            allow_short=self.allow_short,
            settle_on_done=self.settle_on_done,
        )
        return self._env.reset()

    def step(self, action: int):
        if self._env is None:
            raise RuntimeError("step() before reset()")
        return self._env.step(action)

    def action_masks(self) -> np.ndarray:
        """Legal-action mask for the current bar (read by MaskablePPO)."""
        if self._env is None:
            raise RuntimeError("action_masks() before reset()")
        return self._env.action_mask()


__all__ = ["SampledTradingEnv"]
