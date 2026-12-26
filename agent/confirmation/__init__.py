"""Local confirmation for operations with external side effects (README.md, D-003).

This program asks for confirmation, never the model. The model can only request a tool.
Implement Confirmer to use another confirmation channel, such as a mobile app."""
import asyncio
from abc import ABC, abstractmethod


class Confirmer(ABC):
    @abstractmethod
    async def confirm(self, titulo, lineas, palabra):
        """Display the summary and return True only after explicit user confirmation."""


class ConsoleConfirmer(Confirmer):
    def __init__(self, pedir=None, salida=print):
        self.pedir = pedir or self._input
        self.salida = salida

    @staticmethod
    async def _input(texto):
        return await asyncio.get_running_loop().run_in_executor(None, input, texto)

    async def confirm(self, titulo, lineas, palabra):
        self.salida(f"\n=== {titulo} ===")
        for check_line in lineas:
            self.salida(check_line)
        resp = await self.pedir(f"Escribe {palabra} para confirm (cualquier otra cosa cancela): ")
        return resp.strip() == palabra


