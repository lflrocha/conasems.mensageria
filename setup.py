from setuptools import setup, find_namespace_packages

setup(
    name="conasems.mensageria",
    version="0.1.0",
    description="Plataforma de mensageria do Conasems",
    author="Conasems",
    packages=find_namespace_packages(where="src"),
    package_dir={"": "src"},
    python_requires=">=3.8",
    install_requires=[
        "requests",
        "python-dotenv",
        "flask",
        "gunicorn",
        "phonenumbers",
    ],
    zip_safe=False,
)
