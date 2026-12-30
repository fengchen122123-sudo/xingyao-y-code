import re
from pathlib import Path

from setuptools import setup, find_packages


def _get_version():
    version_file = Path(__file__).parent / "core" / "version.py"
    text = version_file.read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise RuntimeError("Unable to find version string in core/version.py")
    return match.group(1)


setup(
    name='ycode',
    version=_get_version(),
    packages=find_packages(exclude=[
        'tests', 'tests.*',
        'build', 'build.*',
        'dist', 'dist.*',
        'mytemp', 'mytemp.*',
        'bench', 'bench.*',
        'frontend', 'frontend.*',
    ]),
    # main 是控制台入口（console_scripts 指向 main:run_cli），启动时会 `import config`；
    # 此前漏打包 config，导致 pip install -e . 后 `ycode` 报 ModuleNotFoundError: No module named 'config'
    py_modules=['main', 'config'],
    install_requires=[
        # 下限为已验证兼容版本，上限锁到下一个大版本，避免上游 breaking change 静默破坏安装
        'rich>=13.0.0,<16',
        'prompt_toolkit>=3.0.0,<4',
        'pyfiglet>=0.8.0,<2',
        'ddgs>=9.0.0,<10',
        'mcp>=1.0.0,<2',
        'psutil>=5.9.0,<8',
        # reportlab 5.2.0 声明 requires pillow>=13；原先的 <13 只是“上限锁到下一个大版本”
        # 的通用防破坏约束，并非已知不兼容，故放宽到 <14 以与 reportlab 兼容
        'pillow>=10.0.0,<14',
        'pywebview>=6.0.0,<8',
        'pystray>=0.19.5,<1',
        'keyring>=25.0.0,<27; sys_platform != "win32"',
    ],
    entry_points={
        'console_scripts': [
            'xingyaocode = main:run_cli',
            'ycode = main:run_cli',
        ]
    },
    extras_require={
        'dev': [
        'pytest>=7.0.0',
        'pytest-mock>=3.0.0',
        ],
    },
)
