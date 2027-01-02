import kz.inurasi.contrastport.core.*;
import java.io.*;
import java.nio.*;
import java.nio.channels.*;

public class TestPkg {
    public static void main(String[] args) throws Exception {
        String pkgPath = args[0];
        String licenseHex = args.length > 1 ? args[1] : "";
        FileInputStream fis = new FileInputStream(pkgPath);
        FileChannel ch = fis.getChannel();
        byte[] headerBytes = new byte[PkgHeader.HEADER_SIZE];
        ByteBuffer hb = ByteBuffer.wrap(headerBytes);
        ch.read(hb, 0);
        PkgHeader h = PkgHeader.parse(headerBytes);
        System.out.println("items=" + h.itemCount + " dataOffset=" + Long.toHexString(h.dataOffset) + " dataSize=" + Long.toHexString(h.dataSize));
        byte[][] kls = EdatDecryptor.klicenseeCandidates(licenseHex);
        System.out.println("candidates=" + kls.length);
        System.out.println("hasEdat=" + PkgExtractor.hasEdatEntries(ch, h));
        File outDir = new File("/tmp/pkgout");
        outDir.mkdirs();
        PkgExtractor.Result r = PkgExtractor.extract(ch, h, outDir, (name, done, total, bytes, tb) -> { System.out.println("progress " + name + " " + done + "/" + total); return true; }, kls);
        System.out.println("files=" + r.files + " skipped=" + r.skipped + " dirs=" + r.dirs + " encrypted=" + r.encrypted + " bytes=" + r.bytes + " cancelled=" + r.cancelled);
        ch.close(); fis.close();
    }
}