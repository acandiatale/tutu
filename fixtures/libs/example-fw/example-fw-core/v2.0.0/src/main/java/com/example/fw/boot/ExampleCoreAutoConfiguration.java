package com.example.fw.boot;

import javax.sql.DataSource;

import com.example.fw.cache.ExampleEhCacheManager;
import com.example.fw.cache.ExampleJCSCacheManager;
import com.example.fw.cache.FwCacheManager;
import com.example.fw.service.ExampleServiceDBLoader;
import com.example.fw.service.ExampleServiceLoader;
import com.example.fw.service.ExampleServiceManagerImpl;
import com.example.fw.service.FwServiceLoader;

import org.springframework.beans.factory.BeanFactory;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

/**
 * The core beans: {@code cacheManager}, {@code serviceLoader}, {@code serviceManager}. Each is registered only when no
 * bean of that name exists, so a definition the project keeps in its XML wins. Collaborators are looked up by bean
 * name, as the classic XML refers to them.
 */
@AutoConfiguration
public class ExampleCoreAutoConfiguration {

    public static final String CACHE_MANAGER = "cacheManager";
    public static final String SERVICE_LOADER = "serviceLoader";
    public static final String SERVICE_MANAGER = "serviceManager";

    @Configuration(proxyBeanMethods = false)
    @ConditionalOnProperty(name = "example.cache.type", havingValue = "ehcache", matchIfMissing = true)
    static class EhCacheConfiguration {

        @Bean(name = CACHE_MANAGER)
        @ConditionalOnMissingBean(name = CACHE_MANAGER)
        ExampleEhCacheManager cacheManager() {
            return new ExampleEhCacheManager();
        }
    }

    @Configuration(proxyBeanMethods = false)
    @ConditionalOnProperty(name = "example.cache.type", havingValue = "jcs")
    static class JcsConfiguration {

        @Bean(name = CACHE_MANAGER)
        @ConditionalOnMissingBean(name = CACHE_MANAGER)
        ExampleJCSCacheManager cacheManager() {
            return new ExampleJCSCacheManager();
        }
    }

    @Configuration(proxyBeanMethods = false)
    @ConditionalOnProperty(name = "example.service.loader", havingValue = "xml", matchIfMissing = true)
    static class XmlLoaderConfiguration {

        @Bean(name = SERVICE_LOADER)
        @ConditionalOnMissingBean(name = SERVICE_LOADER)
        ExampleServiceLoader serviceLoader(Environment env) {
            ExampleServiceLoader loader = new ExampleServiceLoader();
            loader.setRootPath(ExampleSettings.text(env, "service.root-path", "service"));
            loader.setExtraFiles(ExampleSettings.list(env, "service.extra-files"));
            return loader;
        }
    }

    @Configuration(proxyBeanMethods = false)
    @ConditionalOnProperty(name = "example.service.loader", havingValue = "db")
    static class DbLoaderConfiguration {

        @Bean(name = SERVICE_LOADER)
        @ConditionalOnMissingBean(name = SERVICE_LOADER)
        ExampleServiceDBLoader serviceLoader(Environment env, BeanFactory beans) {
            ExampleServiceDBLoader loader = new ExampleServiceDBLoader();
            loader.setRootPath(ExampleSettings.text(env, "service.root-path", "service"));
            if (beans.containsBean("dataSource")) {
                loader.setDataSource(beans.getBean("dataSource", DataSource.class));
            }
            return loader;
        }
    }

    @Bean(name = SERVICE_MANAGER)
    @ConditionalOnMissingBean(name = SERVICE_MANAGER)
    ExampleServiceManagerImpl serviceManager(Environment env, BeanFactory beans) {
        ExampleServiceManagerImpl manager = new ExampleServiceManagerImpl();
        manager.setCacheManager(beans.getBean(CACHE_MANAGER, FwCacheManager.class));
        manager.setServiceLoader(beans.getBean(SERVICE_LOADER, FwServiceLoader.class));
        manager.setPreloading(ExampleSettings.flag(env, "service.preloading", false));
        return manager;
    }
}
