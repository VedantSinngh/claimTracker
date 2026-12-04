/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Standalone output keeps the Docker image small (see Dockerfile, which
  // sets NEXT_OUTPUT=standalone). Vercel and `next start` on Render use the
  // default output, so it is opt-in rather than always on.
  ...(process.env.NEXT_OUTPUT === "standalone" ? { output: "standalone" } : {}),
};

export default nextConfig;
