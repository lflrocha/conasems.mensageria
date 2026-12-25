from setuptools import setup, find_namespace_packages

setup(
    name="conasems.mensageria",
    version="0.1.0",
    description="Plataforma de mensageria do Conasems",
    author="Conasems",
    packages=find_namespace_packages(where="src"),
    package_dir={"": "src"},
    python_requires=">=3.9",
    install_requires=[
        "requests",
        "python-dotenv",
        "flask>=3.1,<4",
        "Flask-Login>=0.6,<1",
        "Flask-WTF>=1.2,<2",
        "gunicorn",
        "phonenumbers",
        "cryptography>=44",
        "qrcode>=8,<9",
    ],
    zip_safe=False,
)
