"""Path of Building export functionality.

Data flow: export_pob tool -> PoBExporter.export_build(character_data)
           -> PoBXMLGenerator (1.0 class/ascendancy ids, PathOfBuilding2 root,
              Build + Tree>Spec with treeVersion) -> URL-safe base64 PoB code.

The exporter used to hand-build a bare <PathOfBuilding><Build className=...>
document: PoB 1.0 rejects any root other than PathOfBuilding2, and the export
carried no Spec, so class and ascendancy were lost for every class.
"""

import logging
from typing import Any, Dict

try:
    from .xml_generator import PoBXMLGenerator
except ImportError:
    from src.pob.xml_generator import PoBXMLGenerator

logger = logging.getLogger(__name__)


class PoBExporter:
    """Export builds to Path of Building format"""

    def __init__(self) -> None:
        self._generator = PoBXMLGenerator()

    async def export_build(self, character_data: Dict[str, Any]) -> str:
        """
        Export character to a PoB share code.

        Args:
            character_data: Character data. Needs "class" (a base class, or an
                ascendancy name as poe.ninja reports it) and optionally
                "ascendancy", "level", "name", "passives"/"passive_tree".

        Returns:
            URL-safe base64 PoB build code

        Raises:
            ValueError: unknown class/ascendancy, mismatch, or encoding failure
        """
        try:
            return self._generator.generate_pob_code(character_data)
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"PoB export failed: {e}")
            raise ValueError(f"Export failed: {str(e)}") from e
