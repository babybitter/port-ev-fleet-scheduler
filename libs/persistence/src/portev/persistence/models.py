"""Every model module, imported at once.

The tables register on the metadata of the base when their module is imported, and
some refer to tables of other modules. Anything that reads the metadata, the
migrations, the import, the tests, imports this module first.
"""

import portev.persistence.decision
import portev.persistence.evaluation
import portev.persistence.master_data
import portev.persistence.runtime  # noqa: F401
