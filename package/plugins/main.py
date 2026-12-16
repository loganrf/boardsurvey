"""Entry point that KiCad starts for the boardsurvey action.

KiCad runs this file with the Python interpreter of the plugin environment.
The working folder is the folder of this file, so the ``boardsurvey``
package next to it can be imported.
"""

import sys

from boardsurvey.app import main

if __name__ == "__main__":
    sys.exit(main())
