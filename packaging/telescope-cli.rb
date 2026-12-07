class TelescopeCli < Formula
  include Language::Python::Virtualenv

  desc "Research agent harness for finance, accounting and management decisions"
  homepage "https://example.invalid/telescope-cli"
  # 미정: U7 tap을 둘 저장소. url과 sha256은 배포할 때 채운다.
  # 로컬 확인은 packaging/local_formula.py가 sdist의 file:// 주소와 sha256을 채운 사본을 만든다.
  url "REPLACE_WITH_SDIST_URL"
  sha256 "REPLACE_WITH_SDIST_SHA256"
  license :cannot_represent

  depends_on "python@3.12"
  depends_on "ripgrep"

  def install
    # 미정: U32 Python 의존 패키지는 resource 블록으로 고정하지 않고, 설치할 때 pip이 받는다.
    virtualenv_create(libexec, "python3.12")
    system libexec/"bin/python", "-m", "pip", "install", "--no-cache-dir", buildpath
    bin.install_symlink libexec/"bin/tele"
  end

  def caveats
    <<~EOS
      첫 실행 전에 할 일:
        1. 사용자 설정 파일은 ~/.config/telescope-cli/config.toml 이다(TELE_CONFIG 환경 변수로 바꿀 수 있다).
        2. 모델 별칭을 등록한다: tele init --alias <별칭> --base-url <주소> --model <모델 이름>
        3. 키는 설정에 적지 않는다. 키가 든 환경 변수의 이름만 --api-key-env로 적는다.
      설치는 사용자 설정과 워크스페이스를 만들지 않는다. 워크스페이스는 tele new <폴더>로 만든다.
    EOS
  end

  test do
    output = shell_output("#{bin}/tele --help")
    assert_match "ask", output
    # 모델과 네트워크를 쓰지 않는다. 별칭 등록은 설정 파일에 적기만 한다.
    ENV["TELE_CONFIG"] = (testpath/"config.toml").to_s
    system bin/"tele", "init", "--alias", "test-a", "--adapter", "command", "--command", "true"
    system bin/"tele", "new", testpath/"ws", "--model", "test-a", "--mode", "external", "--as-of", "2026-01-01"
    assert_predicate testpath/"ws/tele.toml", :exist?
  end
end
