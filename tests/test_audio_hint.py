"""PortAudio install hints follow the distro, with CachyOS/Arch first."""

from osc_cues.audio import (
    InputDevice,
    missing_portaudio_message,
    os_release_ids,
    portaudio_install_command,
)


def test_cachyos_and_arch_use_pacman() -> None:
    assert portaudio_install_command({"cachyos", "arch"}) == "sudo pacman -S portaudio"
    assert portaudio_install_command({"arch"}) == "sudo pacman -S portaudio"


def test_fedora_uses_dnf_and_debian_uses_apt() -> None:
    assert portaudio_install_command({"fedora"}) == "sudo dnf install portaudio"
    assert "libportaudio2" in portaudio_install_command({"ubuntu", "debian"})


def test_unknown_distro_mentions_cachyos_and_fedora() -> None:
    text = portaudio_install_command(set())
    assert "pacman -S portaudio" in text
    assert "dnf install portaudio" in text


def test_missing_message_includes_the_install_command() -> None:
    message = missing_portaudio_message("PortAudio library not found")
    assert "PortAudio library not found" in message
    assert "generator" in message.lower()
    assert "portaudio" in message.lower()


def test_device_label_names_the_host_api() -> None:
    device = InputDevice(0, "Analog", 8, 48000, "ALSA")
    assert device.label == "Analog [ALSA] (8 ch)"
    unnamed = InputDevice(1, "Default", 2, 48000, "")
    assert "[unknown API]" in unnamed.label


def test_os_release_parser() -> None:
    sample = 'NAME="CachyOS Linux"\nID=cachyos\nID_LIKE=arch\n'
    assert os_release_ids(sample) == {"cachyos", "arch"}
