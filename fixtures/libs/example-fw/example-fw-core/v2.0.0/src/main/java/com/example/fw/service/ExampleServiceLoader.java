package com.example.fw.service;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

import org.springframework.core.io.Resource;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;

/**
 * The default service loader ({@code example.service.loader=xml}): service XML files under
 * {@code classpath*:<rootPath>/} plus the extra files.
 */
public class ExampleServiceLoader implements FwServiceLoader {

    public static final String SUFFIX = "-service.xml";

    private String rootPath = "service";
    private List<String> extraFiles = new ArrayList<>();

    @Override
    public String getSource() {
        return "xml";
    }

    @Override
    public List<String> load() {
        List<String> names = new ArrayList<>();
        PathMatchingResourcePatternResolver resolver = new PathMatchingResourcePatternResolver();
        try {
            for (Resource r : resolver.getResources("classpath*:" + rootPath + "/**/*" + SUFFIX)) {
                names.add(r.getFilename());
            }
        } catch (IOException e) {
            throw new IllegalStateException("cannot list the service files under " + rootPath, e);
        }
        names.addAll(extraFiles);
        return names;
    }

    public String getRootPath() {
        return rootPath;
    }

    public void setRootPath(String rootPath) {
        this.rootPath = rootPath;
    }

    public List<String> getExtraFiles() {
        return extraFiles;
    }

    public void setExtraFiles(List<String> extraFiles) {
        this.extraFiles = extraFiles == null ? new ArrayList<>() : new ArrayList<>(extraFiles);
    }

    /** The extra files as one comma-separated string (what the probe of the tests can read). */
    public String getExtraFilesText() {
        return String.join(",", extraFiles);
    }
}
