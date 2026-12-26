"""Record verified Docker identity after successful foundation setup."""

from recovery_tools import checkpoint
from neko_common import VERSION

DEPENDENCIES = ['docker']
DESCRIPTION = 'Note how Docker is set up, so the apps can be used again after Linux is reinstalled'


def run(ctx):
    if not ctx.apply:
        ctx.log('This run only looked: the note for reinstalling Linux was not written.')
        return
    try:
        checkpoint(ctx.config, apply=True)
    except RuntimeError as exc:
        # Say why: the reason is what tells you what to fix.
        tool = f"{ctx.config.get('data_mount', '/srv/nekoserver')}/installer/releases/v{VERSION}/recover.py"
        ctx.log(
            'Setup could not note how Docker is set up. The apps work, but after Linux is reinstalled NekoServer needs that '
            f'note to use them again. Before you reinstall Linux, run  sudo python3 {tool} checkpoint . {exc}'
        )
        return {
            'status': 'needs_setup',
            'reason': 'Setup could not note how Docker is set up, which it needs after Linux is reinstalled. Run setup '
            f'again. {exc}',
        }
    ctx.log('How Docker is set up is noted on the apps drive, for the day Linux is reinstalled.')
