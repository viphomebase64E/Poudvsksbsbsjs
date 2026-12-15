package kz.inurasi.contrast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Ожидания игры Contrast (PS3, NPUB31364) и простое хранилище настроек
 * files/contrast.ini (key=value, как iceage3.ini у базового проекта).
 *
 * Константы — параметры проверки ФАЙЛА ПОЛЬЗОВАТЕЛЯ, а не игровой контент.
 * Игровые данные в APK не входят.
 *
 * ВАЖНО про «md5»: поле pkg_md5 в config/contrast.json — это rap-password
 * (hex .rap-лицензии «прошлой версии»), а НЕ дайджест PKG (см. tools/
 * pkg_analyzer.py: «МД5 прошлой версии — это пароль лицензии (.rap)»).
 * Дайджест самого файла — наблюдение: DE70FEE391D22C9CD7F2BA61043E662B,
 * наблюден на эталонном PKG в CI (md5-гейт NPUB31364) и на устройстве.
 * Ранее здесь стоял rap-password — установка отклоняла ПРАВИЛЬНЫЙ файл
 * («MD5 DE70… не совпадает с D9CF…»); константа ниже — дайджест ФАЙЛА.
 */
public final class ContrastGame {
    public static final String TITLE_ID = "NPUB31364";
    public static final String CONTENT_ID = "UP4133-NPUB31364_00-CONTRASTGAME0001";
    public static final long PKG_SIZE_BYTES = 899578848L;
    public static final String PKG_FILE_MD5 = "DE70FEE391D22C9CD7F2BA61043E662B";

    private ContrastGame() {
    }

    /**
     * Публичные константы SELF-ключей RPCS3 (scetool-формат) для D8 — той же
     * расшифровки EBOOT.BIN → EBOOT.elf, что и в CI (D8/D17). Источник и пины:
     * RPCS3/rpcs3@b8ca6d95 key_vault.cpp SHA-256 a2947ff6…, key_vault.h
     * SHA-256 d5d0cede… (как в tools/fetch_keys.py); NPDRM licence 1/2 идёт
     * ТОЛЬКО личным .rap владельца (D17). Ни .rap, ни личных ключей здесь
     * нет — только публикованные константы формата (D14).
     */
    public static final String SELF_KEYS_TEXT =
            "# SELF keys from RPCS3 Crypto/key_vault (public constants), scetool format\n" +
            "[appldr_0000]\n" +
            "type=SELF\n" +
            "revision=0000\n" +
            "self_type=APP\n" +
            "erk=95F50019E7A68E341FA72EFDF4D60ED376E25CF46BB48DFDD1F080259DC93F04\n" +
            "riv=4A0955D946DB70D691A640BB7FAECC4C\n" +
            "\n" +
            "[appldr_0001]\n" +
            "type=SELF\n" +
            "revision=0001\n" +
            "self_type=APP\n" +
            "erk=79481839C406A632BDB4AC093D73D99AE1587F24CE7E69192C1CD0010274A8AB\n" +
            "riv=6F0F25E1C8C4B7AE70DF968B04521DDA\n" +
            "\n" +
            "[appldr_0002]\n" +
            "type=SELF\n" +
            "revision=0002\n" +
            "self_type=APP\n" +
            "erk=4F89BE98DDD43CAD343F5BA6B1A133B0A971566F770484AAC20B5DD1DC9FA06A\n" +
            "riv=90C127A9B43BA9D8E89FE6529E25206F\n" +
            "\n" +
            "[appldr_0003]\n" +
            "type=SELF\n" +
            "revision=0003\n" +
            "self_type=APP\n" +
            "erk=C1E6A351FCED6A0636BFCB6801A0942DB7C28BDFC5E0A053A3F52F52FCE9754E\n" +
            "riv=E0908163F457576440466ACAA443AE7C\n" +
            "\n" +
            "[appldr_0004]\n" +
            "type=SELF\n" +
            "revision=0004\n" +
            "self_type=APP\n" +
            "erk=838F5860CF97CDAD75B399CA44F4C214CDF951AC795298D71DF3C3B7E93AAEDA\n" +
            "riv=7FDBB2E924D182BB0D69844ADC4ECA5B\n" +
            "\n" +
            "[appldr_0005]\n" +
            "type=SELF\n" +
            "revision=0005\n" +
            "self_type=APP\n" +
            "erk=C109AB56593DE5BE8BA190578E7D8109346E86A11088B42C727E2B793FD64BDC\n" +
            "riv=15D3F191295C94B09B71EBDE088A187A\n" +
            "\n" +
            "[appldr_0006]\n" +
            "type=SELF\n" +
            "revision=0006\n" +
            "self_type=APP\n" +
            "erk=6DFD7AFB470D2B2C955AB22264B1FF3C67F180983B26C01615DE9F2ECCBE7F41\n" +
            "riv=24BD1C19D2A8286B8ACE39E4A37801C2\n" +
            "\n" +
            "[appldr_0007]\n" +
            "type=SELF\n" +
            "revision=0007\n" +
            "self_type=APP\n" +
            "erk=945B99C0E69CAF0558C588B95FF41B232660ECB017741F3218C12F9DFDEEDE55\n" +
            "riv=1D5EFBE7C5D34AD60F9FBC46A5977FCE\n" +
            "\n" +
            "[appldr_0008]\n" +
            "type=SELF\n" +
            "revision=0008\n" +
            "self_type=APP\n" +
            "erk=2C9E8969EC44DFB6A8771DC7F7FDFBCCAF329EC3EC070900CABB23742A9A6E13\n" +
            "riv=5A4CEFD5A9C3C093D0B9352376D19405\n" +
            "\n" +
            "[appldr_0009]\n" +
            "type=SELF\n" +
            "revision=0009\n" +
            "self_type=APP\n" +
            "erk=F69E4A2934F114D89F386CE766388366CDD210F1D8913E3B973257F1201D632B\n" +
            "riv=F4D535069301EE888CC2A852DB654461\n" +
            "\n" +
            "[appldr_000A]\n" +
            "type=SELF\n" +
            "revision=000A\n" +
            "self_type=APP\n" +
            "erk=29805302E7C92F204009161CA93F776A072141A8C46A108E571C46D473A176A3\n" +
            "riv=5D1FAB844107676ABCDFC25EAEBCB633\n" +
            "\n" +
            "[appldr_000B]\n" +
            "type=SELF\n" +
            "revision=000B\n" +
            "self_type=APP\n" +
            "erk=A4C97402CC8A71BC7748661FE9CE7DF44DCE95D0D58938A59F47B9E9DBA7BFC3\n" +
            "riv=E4792F2B9DB30CB8D1596077A13FB3B5\n" +
            "\n" +
            "[appldr_000C]\n" +
            "type=SELF\n" +
            "revision=000C\n" +
            "self_type=APP\n" +
            "erk=9814EFFF67B7074D1B263BF85BDC8576CE9DEC914123971B169472A1BC2387FA\n" +
            "riv=D43B1FA8BE15714B3078C23908BB2BCA\n" +
            "\n" +
            "[appldr_000D]\n" +
            "type=SELF\n" +
            "revision=000D\n" +
            "self_type=APP\n" +
            "erk=03B4C421E0C0DE708C0F0B71C24E3EE04306AE7383D8C5621394CCB99FF7A194\n" +
            "riv=5ADB9EAFE897B54CB1060D6885BE22CF\n" +
            "\n" +
            "[appldr_000E]\n" +
            "type=SELF\n" +
            "revision=000E\n" +
            "self_type=APP\n" +
            "erk=39A870173C226EB8A3EEE9CA6FB675E82039B2D0CCB22653BFCE4DB013BAEA03\n" +
            "riv=90266C98CBAA06C1BF145FF760EA1B45\n" +
            "\n" +
            "[appldr_000F]\n" +
            "type=SELF\n" +
            "revision=000F\n" +
            "self_type=APP\n" +
            "erk=FD52DFA7C6EEF5679628D12E267AA863B9365E6DB95470949CFD235B3FCA0F3B\n" +
            "riv=64F50296CF8CF49CD7C643572887DA0B\n" +
            "\n" +
            "[appldr_0010]\n" +
            "type=SELF\n" +
            "revision=0010\n" +
            "self_type=APP\n" +
            "erk=A5E51AD8F32FFBDE808972ACEE46397F2D3FE6BC823C8218EF875EE3A9B0584F\n" +
            "riv=7A203D5112F799979DF0E1B8B5B52AA4\n" +
            "\n" +
            "[appldr_0011]\n" +
            "type=SELF\n" +
            "revision=0011\n" +
            "self_type=APP\n" +
            "erk=0F8EAB8884A51D092D7250597388E3B8B75444AC138B9D36E5C7C5B8C3DF18FD\n" +
            "riv=97AF39C383E7EF1C98FA447C597EA8FE\n" +
            "\n" +
            "[appldr_0013]\n" +
            "type=SELF\n" +
            "revision=0013\n" +
            "self_type=APP\n" +
            "erk=DBF62D76FC81C8AC92372A9D631DDC9219F152C59C4B20BFF8F96B64AB065E94\n" +
            "riv=CB5DD4BE8CF115FFB25801BC6086E729\n" +
            "\n" +
            "[appldr_0014]\n" +
            "type=SELF\n" +
            "revision=0014\n" +
            "self_type=APP\n" +
            "erk=491B0D72BB21ED115950379F4564CE784A4BFAABB00E8CB71294B192B7B9F88E\n" +
            "riv=F98843588FED8B0E62D7DDCB6F0CECF4\n" +
            "\n" +
            "[appldr_0016]\n" +
            "type=SELF\n" +
            "revision=0016\n" +
            "self_type=APP\n" +
            "erk=A106692224F1E91E1C4EBAD4A25FBFF66B4B13E88D878E8CD072F23CD1C5BF7C\n" +
            "riv=62773C70BD749269C0AFD1F12E73909E\n" +
            "\n" +
            "[appldr_0017]\n" +
            "type=SELF\n" +
            "revision=0017\n" +
            "self_type=APP\n" +
            "erk=4E104DCE09BA878C75DA98D0B1636F0E5F058328D81419E2A3D22AB0256FDF46\n" +
            "riv=954A86C4629E116532304A740862EF85\n" +
            "\n" +
            "[appldr_0018]\n" +
            "type=SELF\n" +
            "revision=0018\n" +
            "self_type=APP\n" +
            "erk=1F876AB252DDBCB70E74DC4A20CD8ED51E330E62490E652F862877E8D8D0F997\n" +
            "riv=BF8D6B1887FA88E6D85C2EDB2FBEC147\n" +
            "\n" +
            "[appldr_0019]\n" +
            "type=SELF\n" +
            "revision=0019\n" +
            "self_type=APP\n" +
            "erk=3236B9937174DF1DC12EC2DD8A318A0EA4D3ECDEA5DFB4AC1B8278447000C297\n" +
            "riv=6153DEE781B8ADDC6A439498B816DC46\n" +
            "\n" +
            "[appldr_001A]\n" +
            "type=SELF\n" +
            "revision=001A\n" +
            "self_type=APP\n" +
            "erk=5EFD1E9961462794E3B9EF2A4D0C1F46F642AAE053B5025504130590E66F19C9\n" +
            "riv=1AC8FA3B3C90F8FDE639515F91B58327\n" +
            "\n" +
            "[appldr_001B]\n" +
            "type=SELF\n" +
            "revision=001B\n" +
            "self_type=APP\n" +
            "erk=66637570D1DEC098467DB207BAEA786861964D0964D4DBAF89E76F46955D181B\n" +
            "riv=9F7B5713A5ED59F6B35CD8F8A165D4B8\n" +
            "\n" +
            "[appldr_001C]\n" +
            "type=SELF\n" +
            "revision=001C\n" +
            "self_type=APP\n" +
            "erk=CFF025375BA0079226BE01F4A31F346D79F62CFB643CA910E16CF60BD9092752\n" +
            "riv=FD40664E2EBBA01BF359B0DCDF543DA4\n" +
            "\n" +
            "[appldr_001D]\n" +
            "type=SELF\n" +
            "revision=001D\n" +
            "self_type=APP\n" +
            "erk=D202174EB65A62048F3674B59EF6FE72E1872962F3E1CD658DE8D7AF71DA1F3E\n" +
            "riv=ACB9945914EBB7B9A31ECE320AE09F2D\n" +
            "\n" +
            "[npdrm_0001]\n" +
            "type=SELF\n" +
            "revision=0001\n" +
            "self_type=NPDRM\n" +
            "erk=F9EDD0301F770FABBA8863D9897F0FEA6551B09431F61312654E28F43533EA6B\n" +
            "riv=A551CCB4A42C37A734A2B4F9657D5540\n" +
            "\n" +
            "[npdrm_0002]\n" +
            "type=SELF\n" +
            "revision=0002\n" +
            "self_type=NPDRM\n" +
            "erk=8E737230C80E66AD0162EDDD32F1F774EE5E4E187449F19079437A508FCF9C86\n" +
            "riv=7AAECC60AD12AED90C348D8C11D2BED5\n" +
            "\n" +
            "[npdrm_0003]\n" +
            "type=SELF\n" +
            "revision=0003\n" +
            "self_type=NPDRM\n" +
            "erk=1B715B0C3E8DC4C1A5772EBA9C5D34F7CCFE5B82025D453F3167566497239664\n" +
            "riv=E31E206FBB8AEA27FAB0D9A2FFB6B62F\n" +
            "\n" +
            "[npdrm_0004]\n" +
            "type=SELF\n" +
            "revision=0004\n" +
            "self_type=NPDRM\n" +
            "erk=BB4DBF66B744A33934172D9F8379A7A5EA74CB0F559BB95D0E7AECE91702B706\n" +
            "riv=ADF7B207A15AC601110E61DDFC210AF6\n" +
            "\n" +
            "[npdrm_0006]\n" +
            "type=SELF\n" +
            "revision=0006\n" +
            "self_type=NPDRM\n" +
            "erk=8B4C52849765D2B5FA3D5628AFB17644D52B9FFEE235B4C0DB72A62867EAA020\n" +
            "riv=05719DF1B1D0306C03910ADDCE4AF887\n" +
            "\n" +
            "[npdrm_0007]\n" +
            "type=SELF\n" +
            "revision=0007\n" +
            "self_type=NPDRM\n" +
            "erk=3946DFAA141718C7BE339A0D6C26301C76B568AEBC5CD52652F2E2E0297437C3\n" +
            "riv=E4897BE553AE025CDCBF2B15D1C9234E\n" +
            "\n" +
            "[npdrm_0009]\n" +
            "type=SELF\n" +
            "revision=0009\n" +
            "self_type=NPDRM\n" +
            "erk=0786F4B0CA5937F515BDCE188F569B2EF3109A4DA0780A7AA07BD89C3350810A\n" +
            "riv=04AD3C2F122A3B35E804850CAD142C6D\n" +
            "\n" +
            "[npdrm_000A]\n" +
            "type=SELF\n" +
            "revision=000A\n" +
            "self_type=NPDRM\n" +
            "erk=03C21AD78FBB6A3D425E9AAB1298F9FD70E29FD4E6E3A3C151205DA50C413DE4\n" +
            "riv=0A99D4D4F8301A88052D714AD2FB565E\n" +
            "\n" +
            "[npdrm_000C]\n" +
            "type=SELF\n" +
            "revision=000C\n" +
            "self_type=NPDRM\n" +
            "erk=357EBBEA265FAEC271182D571C6CD2F62CFA04D325588F213DB6B2E0ED166D92\n" +
            "riv=D26E6DD2B74CD78E866E742E5571B84F\n" +
            "\n" +
            "[npdrm_000D]\n" +
            "type=SELF\n" +
            "revision=000D\n" +
            "self_type=NPDRM\n" +
            "erk=337A51416105B56E40D7CAF1B954CDAF4E7645F28379904F35F27E81CA7B6957\n" +
            "riv=8405C88E042280DBD794EC7E22B74002\n" +
            "\n" +
            "[npdrm_000F]\n" +
            "type=SELF\n" +
            "revision=000F\n" +
            "self_type=NPDRM\n" +
            "erk=135C098CBE6A3E037EBE9F2BB9B30218DDE8D68217346F9AD33203352FBB3291\n" +
            "riv=4070C898C2EAAD1634A288AA547A35A8\n" +
            "\n" +
            "[npdrm_0010]\n" +
            "type=SELF\n" +
            "revision=0010\n" +
            "self_type=NPDRM\n" +
            "erk=4B3CD10F6A6AA7D99F9B3A660C35ADE08EF01C2C336B9E46D1BB5678B4261A61\n" +
            "riv=C0F2AB86E6E0457552DB50D7219371C5\n" +
            "\n" +
            "[npdrm_0013]\n" +
            "type=SELF\n" +
            "revision=0013\n" +
            "self_type=NPDRM\n" +
            "erk=265C93CF48562EC5D18773BEB7689B8AD10C5EB6D21421455DEBC4FB128CBF46\n" +
            "riv=8DEA5FF959682A9B98B688CEA1EF4A1D\n" +
            "\n" +
            "[npdrm_0016]\n" +
            "type=SELF\n" +
            "revision=0016\n" +
            "self_type=NPDRM\n" +
            "erk=7910340483E419E55F0D33E4EA5410EEEC3AF47814667ECA2AA9D75602B14D4B\n" +
            "riv=4AD981431B98DFD39B6388EDAD742A8E\n" +
            "\n" +
            "[npdrm_0019]\n" +
            "type=SELF\n" +
            "revision=0019\n" +
            "self_type=NPDRM\n" +
            "erk=FBDA75963FE690CFF35B7AA7B408CF631744EDEF5F7931A04D58FD6A921FFDB3\n" +
            "riv=F72C1D80FFDA2E3BF085F4133E6D2805\n" +
            "\n" +
            "[npdrm_001C]\n" +
            "type=SELF\n" +
            "revision=001C\n" +
            "self_type=NPDRM\n" +
            "erk=8103EA9DB790578219C4CEDF0592B43064A7D98B601B6C7BC45108C4047AA80F\n" +
            "riv=246F4B8328BE6A2D394EDE20479247C5\n" +
            "\n" +
            "[NP_klic_free]\n" +
            "key=72F990788F9CFF745725F08E4C128387\n" +
            "\n" +
            "[NP_klic_key]\n" +
            "key=F2FBCA7A75B04EDC1390638CCDFDD1EE\n" +
            "\n" +
            "[rap_key]\n" +
            "key=869F7745C13FD890CCF29188E3CC3EDF\n";

    /** Ключи и подписи строк настроек. Значения пишутся в contrast.ini. */
    public static final String INI_FILE = "contrast.ini";

    public static String get(File ini, String key, String fallback) {
        for (String line : readLines(ini)) {
            int eq = line.indexOf('=');
            if (eq > 0 && line.substring(0, eq).trim().equals(key)) {
                return line.substring(eq + 1).trim();
            }
        }
        return fallback;
    }

    public static void set(File ini, String key, String value) {
        List<String> lines = readLines(ini);
        List<String> out = new ArrayList<>();
        boolean replaced = false;
        for (String line : lines) {
            int eq = line.indexOf('=');
            if (eq > 0 && line.substring(0, eq).trim().equals(key)) {
                out.add(key + "=" + value);
                replaced = true;
            } else if (!line.trim().isEmpty()) {
                out.add(line);
            }
        }
        if (!replaced) {
            out.add(key + "=" + value);
        }
        try {
            FileOutputStream stream = new FileOutputStream(ini);
            StringBuilder sb = new StringBuilder();
            for (String line : out) {
                sb.append(line).append('\n');
            }
            stream.write(sb.toString().getBytes(StandardCharsets.UTF_8));
            stream.close();
        } catch (IOException ignored) {
        }
    }

    private static List<String> readLines(File ini) {
        List<String> lines = new ArrayList<>();
        if (ini == null || !ini.isFile()) {
            return lines;
        }
        try {
            FileInputStream in = new FileInputStream(ini);
            byte[] data = new byte[(int) ini.length()];
            int got = 0;
            while (got < data.length) {
                int n = in.read(data, got, data.length - got);
                if (n < 0) {
                    break;
                }
                got += n;
            }
            in.close();
            for (String line : new String(data, 0, got, StandardCharsets.UTF_8).split("\n")) {
                lines.add(line.trim());
            }
        } catch (IOException ignored) {
        }
        return lines;
    }
}
